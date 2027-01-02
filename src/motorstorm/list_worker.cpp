/* MS_LIST_WORKER: the object lists of the renderer on helper threads.
 *
 * Three calls write most of the RSX commands of a race frame, all on the main
 * thread: SceneObjectList renders the shadow objects (0x6C379C) and the world
 * objects (0x6C6C5C), and AmbOccVolRenderManager::Render (0x74ED74) draws the
 * occlusion volumes that these lists registered. A second copy of their lifted
 * functions (scripts/gen_list_worker.py) reads and writes guest memory through
 * a page map (list_worker_memory.h), so what the copy writes stays in its own
 * pages. A helper thread can run it while the main thread continues.
 *
 *   0  off (default)
 *   1  compare: the copy runs first, then the game's list, both on the main
 *      thread. The command words and all written pages must be equal.
 *   2  the copy replaces the list, but the main thread waits for it at once
 *   3  the copy runs while the main thread continues
 *   4  as 3, and the main thread runs a second copy first. The command words of
 *      both must be equal: it shows if the main thread disturbs the helper.
 *
 * In modes 2 to 4 the copy writes its commands to a buffer of its own. The
 * main thread puts a JUMP to that buffer in its command list, and the buffer
 * ends with a JUMP back. The first word of the buffer is a JUMP to itself,
 * which holds the reader until the copy is ready. The frame is submitted after
 * all copies of the frame are ready (list_worker_join).
 *
 * Both sides continue without a bound technique and without remembered vertex
 * streams, index buffer and textures (forget_bindings), and the copy ends with
 * the cull face of its start. So neither side depends on the state that the
 * other one leaves on the GPU.
 *
 * The main thread may change memory that a running copy still has to read. The
 * functions that write techniques, their parameters and pixel buffers store
 * through list_worker_guard.h: before the first store to a page, each running
 * copy that ever used the page gets its own page with the old contents. The
 * other running copies get a pointer to one copy of them (Job::old), and take
 * it if they use the page later.
 *
 * Memory that held a surface of the RSX can hold other data later. The renderer
 * marks such pages, and the lifted code asks it before each load from them
 * (guest_read_sync.h). The copy does the same. It learns of a new mark when it
 * first uses the page, else at the end of the frame (find_marks).
 *
 * A copy that needs a function outside of its set stops. The main thread then
 * runs the game's list into the same buffer (run_original), with the memory of
 * that time. */
#include "motorstorm/list_worker_memory.h"
#include "ps3emu/guest_read_sync.h"
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstddef>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
#include <immintrin.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#include <sys/mman.h>
#endif

extern "C" uint8_t* vm_base;
extern "C" PPU_THREAD_LOCAL void (*g_trampoline_fn)(void*);
extern "C" PPU_THREAD_LOCAL ppu_context* g_active_ctx;
extern "C" int32_t cellGcmMapMainMemory(uint32_t ea, uint32_t size, uint32_t* offset);
extern "C" int32_t cellGcmAddressToOffset(uint32_t address, uint32_t* offset);
extern "C" void cellGcm_put_kick(void);
extern "C" uint32_t cellGcm_fifo_get(void); /* the word that the reader of the commands stands at */
extern "C" const list_worker_entry list_worker_functions[];
extern "C" const unsigned list_worker_function_count;
void game_original_shadow_objects(ppu_context*);
void game_original_world_objects(ppu_context*);
void game_original_occlusion_render(ppu_context*);
void func_0087D278(ppu_context*); /* PVSPPUThread::Wait */
void func_007BC87C(ppu_context*); /* Technique::UnBind */

extern "C" uint32_t list_worker_active;
extern "C" uint32_t list_worker_seen[1u << 20];
uint32_t list_worker_active = 0, list_worker_seen[1u << 20]; /* list_worker_guard.h */
void list_worker_share(uint32_t page);

namespace {
using Clock = std::chrono::steady_clock;
constexpr uint32_t kCommands = 0x10276F24u; /* GcKernel::ms_context: begin, end, current */
constexpr uint32_t kStackTop = 0x0FF00000u, kStackSave = 0x20000u;
constexpr uint32_t kArena = 0x70000000u, kSlotSize = 0x100000u, kSlots = 64u, kFrames = 3u;
/* Mode 4 has one more region of kSlots buffers for its second copies. */
constexpr uint32_t kRenderSystem = 0x420u; /* bytes of RenderSystemATG that the fallback restores */
constexpr uint32_t kUnbind = 0x007BC87Cu;
constexpr double kReportMicros = 5e6;
constexpr double kSpinMicros = 200.0; /* two lists of a frame are often less than 0.2 ms apart */
/* Pages with statics that both sides write: bDiscard, pRenderingSceneObjectList, the instance number. */
constexpr uint32_t kStatics[] = {0x101A9u, 0x1018Fu, 0x10068u};
/* AmbOccVolRenderManager: the lists register the instances with an occlusion
 * volume (three words each, from +4), Render draws them and sets the count to 0. */
constexpr uint32_t kOcclusion = 0x101A9260u, kOcclusionCount = 0x5A4u, kOcclusionMax = 0x78u, kOcclusionEntry = 12u;
/* The pointer to it. At the end of a race the game gives the manager up (MotorStormRender::preUnLoad) and sets this to 0.
 * GetRenderManager then makes a new one, with an empty table, in the same place: viewRenderWorld calls it behind the lists. */
constexpr uint32_t kOcclusionManager = 0x101A9864u;
struct Kind { const char* name; uint32_t address; void (*original)(ppu_context*); };
constexpr uint32_t kLists = 2u, kOcclusionKind = 2u, kKindCount = 3u;
const Kind kKinds[kKindCount] = {{"shadow", 0x006C379Cu, game_original_shadow_objects}, {"world", 0x006C6C5Cu, game_original_world_objects}, {"occlusion", 0x0074ED74u, game_original_occlusion_render}};

uint32_t load(const uint8_t* base, uint32_t ea) { uint32_t v; memcpy(&v, base + ea, 4); return __builtin_bswap32(v); }
void store(uint8_t* base, uint32_t ea, uint32_t v) { v = __builtin_bswap32(v); memcpy(base + ea, &v, 4); }
void drain(ppu_context* c) {
    while (g_trampoline_fn) { void (*f)(void*) = g_trampoline_fn; g_trampoline_fn = nullptr; f(c); }
}
/* A call through a pointer makes its registers the active ones of the thread, and the atomics of the runtime look for the
 * reservation there. Registers that end with a call must not stay the active ones. */
struct KeepActive {
    ppu_context* const active = g_active_ctx;
    ~KeepActive() { g_active_ctx = active; }
};
double micros(Clock::time_point a, Clock::time_point b) { return std::chrono::duration<double, std::micro>(b - a).count(); }

bool marked(uint32_t page) { return vm_read_sync_page(page) != 0; }
/* The guest page, after the renderer wrote what it still held for it. */
const uint8_t* guest_page(uint32_t page) {
    vm_cpu_read_sync(page << 12, 4096);
    return vm_base + (static_cast<uint64_t>(page) << 12);
}
void note_page(uint32_t page);

struct Miss { uint32_t address; };
/* The visibility job of a list (PVSPPUThread: 1 at +0x20 while nobody has waited
 * for it, its marker at +0x38 and its job queue at +0x3C). The queue is at the
 * marker when the count of taken jobs and those of all six lanes reached it. */
struct Visible {
    uint32_t owner = 0, marker = 0;
    bool done() const {
        uint32_t least = half(owner + 18u);
        std::atomic_thread_fence(std::memory_order_seq_cst);
        for (uint32_t lane = 0; lane < 6; lane++) {
            const uint32_t active = half(owner + 20u + lane * 2u);
            if (active < least) least = active;
        }
        std::atomic_thread_fence(std::memory_order_acquire); /* before the objects */
        return least >= marker;
    }
    static uint32_t half(uint32_t ea) { return static_cast<uint32_t>(vm_base[ea]) << 8 | vm_base[ea + 1u]; }
};
struct Job {
    list_worker_frame frame{}; /* first: the lifted code gets a pointer to it */
    std::vector<uint32_t> claimed, shared; /* shared: the pages that the main thread copied for the worker */
    std::vector<uint8_t> committed;
    const uint8_t** old = nullptr; /* per page: the contents before a store of the main thread, for a first use after it */
    std::vector<uint32_t> passed;  /* the pages with an entry in `old` */
    ppu_context entry{};
    uint32_t kind = 0, slot = 0, back = 0, system = 0, missed = 0, used = 0, csr = 0, cull = 0, offset = 0;
    std::vector<uint8_t> system_copy, stack_copy;
    Visible visible;                /* the copy waits for this job, when it has an owner */
    uint32_t objects = 0;           /* that it then found */
    uint32_t occlusion_from = 0;    /* the count at the start of the list */
    bool old_table = false;         /* the game makes a new table behind the list */
    std::vector<uint8_t> occlusion; /* what the list registered */
    std::vector<uint8_t> table;     /* the game's table at the start, with the count */
    uint32_t first = 0, index = 0;  /* occlusion: its volumes come from the jobs first..index-1 */
    bool finished = false;
    double time = 0;
    std::atomic<int> state{0}; /* 0 free, 1 waiting, 2 ready, 3 stopped */

    bool open() {
#ifdef _WIN32
        void* own = VirtualAlloc(nullptr, 0x100010000ull, MEM_RESERVE, PAGE_READWRITE);
        if (!own) return false;
#else
        void* own = mmap(nullptr, 0x100010000ull, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
        if (own == MAP_FAILED) return false;
#endif
        frame.base[0] = vm_base;
        frame.base[1] = static_cast<uint8_t*>(own);
        frame.pages = static_cast<uint8_t*>(calloc(1u << 20, 1));
        old = static_cast<const uint8_t**>(calloc(1u << 20, sizeof *old));
        committed.assign(1u << 16, 0);
        return frame.pages && old;
    }
    /* A job that is never used gives its address space back. */
    void close() {
#ifdef _WIN32
        if (frame.base[1]) VirtualFree(frame.base[1], 0, MEM_RELEASE);
#else
        if (frame.base[1]) munmap(frame.base[1], 0x100010000ull);
#endif
        free(frame.pages);
        free(old);
        frame.base[1] = frame.pages = nullptr;
        old = nullptr;
    }
    void claim(uint32_t page) { if (copy(page)) claimed.push_back(page); }
    /* The first read of a page, and each read of a marked page. The main thread
     * sets `old` before it looks at the state of the page again, so one of the
     * two sees the other. */
    void use(uint32_t ea, size_t size) {
        const uint32_t page = ea >> 12;
        uint8_t held = 0;
        if (__atomic_compare_exchange_n(&frame.pages[page], &held, marked(page) ? 16 : 8, false, __ATOMIC_SEQ_CST, __ATOMIC_ACQUIRE)) note_page(page);
        if (__atomic_load_n(&old[page], __ATOMIC_SEQ_CST)) claim(page);
        if (__atomic_load_n(&frame.pages[page], __ATOMIC_ACQUIRE) == 16) vm_cpu_read_sync(ea, static_cast<uint32_t>(size));
    }
    bool copy(uint32_t page) {
        for (uint8_t held = __atomic_load_n(&frame.pages[page], __ATOMIC_ACQUIRE);;) {
            if (held == 4) { _mm_pause(); held = __atomic_load_n(&frame.pages[page], __ATOMIC_ACQUIRE); continue; }
            if (held & 3u) return false;
            if (__atomic_compare_exchange_n(&frame.pages[page], &held, 4, false, __ATOMIC_SEQ_CST, __ATOMIC_ACQUIRE)) {
                if (!held) note_page(page);
                break;
            }
        }
#ifdef _WIN32
        if (!committed[page >> 4]) {
            if (!VirtualAlloc(frame.base[1] + (static_cast<uint64_t>(page >> 4) << 16), 0x10000, MEM_COMMIT, PAGE_READWRITE)) {
                fprintf(stderr, "[listw] no memory for a page of a list copy\n");
                abort();
            }
            committed[page >> 4] = 1;
        }
#endif
        const uint8_t* before = __atomic_load_n(&old[page], __ATOMIC_SEQ_CST);
        memcpy(frame.base[1] + (static_cast<uint64_t>(page) << 12), before ? before : guest_page(page), 4096);
        __atomic_store_n(&frame.pages[page], 1, __ATOMIC_RELEASE);
        return true;
    }
    void clear() {
        for (uint32_t page : claimed) frame.pages[page] = marked(page) ? 16 : 8;
        for (uint32_t page : shared) frame.pages[page] = marked(page) ? 16 : 8;
        claimed.clear();
        shared.clear();
        for (uint32_t page : passed) old[page] = nullptr;
        passed.clear();
        if (slot) memset(frame.pages + (slot >> 12), 0, kSlotSize >> 12);
    }
    uint32_t own(uint32_t ea) const { return load(frame.base[frame.pages[ea >> 12] & 1u], ea); }
};
static_assert(offsetof(list_worker_frame, context) == 0);

/* The value of a switch from `first` to `last`, or `initial` when it is not set. */
int setting(const char* name, int initial, int first, int last) {
    const char* text = getenv(name);
    if (!text || !*text) return initial;
    char* end = nullptr;
    const long value = strtol(text, &end, 10);
    if (*end || value < first || value > last)
        throw std::runtime_error(std::string(name) + " must be " + std::to_string(first) + " to " + std::to_string(last));
    return static_cast<int>(value);
}
struct State {
    const int mode = setting("MS_LIST_WORKER", 0, 0, 4);
    const int lists = setting("MS_LIST_WORKER_LISTS", 7, 1, 7); /* 1 shadow, 2 world, 4 occlusion volumes */
    const int threads = setting("MS_LIST_WORKER_THREADS", 2, 1, 8);
    const uint32_t minimum = static_cast<uint32_t>(setting("MS_LIST_WORKER_MIN", 2, 0, 100000)); /* objects of a list that is worth a start */
    const bool late = setting("MS_LIST_WORKER_LATE", 1, 0, 1); /* the helper waits for the visibility job, not the main thread */
    bool opened = false, failed = false;
    uint32_t io = 0, scratch = 0, frame = 0, count = 0;
    uint32_t base = 1; /* list_worker_active is base + count */
    uint32_t merged = 0; /* jobs whose occlusion volumes are in the game's table */
    std::atomic<Job*> order[kSlots]{};
    Job jobs[kSlots], checks[kSlots];
    std::vector<std::unique_ptr<uint8_t[]>> old_pages; /* for Job::old, used again in each frame */
    uint32_t old_count = 0;
    std::vector<void (*)(ppu_context*)> table;
    std::vector<uint32_t> keys;
    std::vector<uint32_t> missed; /* the functions outside of the set, each once */
    std::vector<uint8_t> known;      /* per page: 1 = in `used`, 2 = and marked */
    std::vector<uint32_t> used;      /* the pages that the copies used so far */
    std::mutex used_lock;
    std::mutex lock;
    std::condition_variable wake;
    std::atomic<uint32_t> queued{0}, taken{0}, sleeping{0};
    std::atomic<bool> stop{false}; /* the process ends */
    std::atomic<int> helpers{0};   /* threads that did not end yet */
    /* the [listw] report */
    Clock::time_point last{};
    uint32_t runs[kKindCount]{}, wrong[kKindCount]{}, stopped = 0, frames = 0, shares = 0, passes = 0, late_starts = 0;
    double copy_time[kKindCount]{}, game_time[kKindCount]{}, start_time = 0, wait_time = 0, merge_time = 0;
    uint64_t words[kKindCount]{}, pages[kKindCount]{};
};
void thread_main();
State& state() { static State* s = new State; return *s; }
thread_local bool main_thread = false; /* the thread that runs the lists */
constexpr double kStopMicros = 2e6;

/* exit() leaves the helpers running, but a copy reads the memory of the game and can wait for the
 * renderer. So the end of the process waits until each helper is out of its copy. */
void stop_helpers() {
    State& s = state();
    {
        std::lock_guard<std::mutex> guard(s.lock);
        s.stop.store(true);
    }
    s.wake.notify_all();
    for (const Clock::time_point t0 = Clock::now(); s.helpers.load() && micros(t0, Clock::now()) < kStopMicros;)
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    if (const int left = s.helpers.load()) fprintf(stderr, "[listw] %d helpers did not end\n", left);
}

void note_page(uint32_t page) {
    State& s = state();
    if (__atomic_exchange_n(&s.known[page], 1, __ATOMIC_RELAXED)) return;
    std::lock_guard<std::mutex> guard(s.used_lock);
    s.used.push_back(page);
}
/* Main thread, no copy runs: the pages that the renderer marked after their first use. */
void find_marks() {
    State& s = state();
    for (uint32_t page : s.used) {
        if (s.known[page] == 2 || !marked(page)) continue;
        s.known[page] = 2;
        for (uint32_t n = 0; n < kSlots; n++)
            for (Job* job : {&s.jobs[n], &s.checks[n]})
                if (job->frame.pages && job->frame.pages[page] == 8) job->frame.pages[page] = 16;
    }
}

void (*find(uint32_t address))(ppu_context*) {
    State& s = state();
    const uint32_t mask = static_cast<uint32_t>(s.keys.size()) - 1u;
    for (uint32_t i = (address >> 2) * 0x9E3779B1u >> 16;; i++) {
        if (s.keys[i & mask] == address) return s.table[i & mask];
        if (!s.keys[i & mask]) return nullptr;
    }
}

/* The game's lists stay for the rest of the process. */
bool give_up(const char* why) {
    State& s = state();
    for (Job& job : s.jobs) job.close();
    for (Job& job : s.checks) job.close();
    s.failed = true;
    fprintf(stderr, "[listw] %s, the game's lists stay\n", why);
    return false;
}
bool open() {
    State& s = state();
    if (s.opened) return !s.failed;
    s.opened = true;
    s.known.assign(1u << 20, 0);
    for (Job& job : s.jobs) s.failed |= !job.open();
    for (Job& job : s.checks) s.failed |= s.mode == 4 && !job.open();
    if (s.failed) return give_up("no address space for the copies");
    const uint32_t size = kSlotSize * kSlots * (s.mode == 4 ? kFrames + 1u : kFrames);
    if (cellGcmMapMainMemory(kArena, size, reinterpret_cast<uint32_t*>(static_cast<uintptr_t>(kArena))) != 0) return give_up("no IO mapping");
    s.io = load(vm_base, kArena);
    s.scratch = kArena + size - 16u; /* behind the end of the last buffer */
    s.keys.assign(4096, 0);
    s.table.assign(4096, nullptr);
    for (unsigned n = 0; n < list_worker_function_count; n++) {
        const uint32_t address = list_worker_functions[n].address;
        uint32_t i = (address >> 2) * 0x9E3779B1u >> 16;
        while (s.keys[i & 4095u]) i++;
        s.keys[i & 4095u] = address;
        s.table[i & 4095u] = list_worker_functions[n].function;
    }
    fprintf(stderr, "[listw] mode=%d lists=%d threads=%d min=%u functions=%u io=0x%08X\n", s.mode, s.lists, s.threads, s.minimum, list_worker_function_count, s.io);
    if (s.mode > 1) {
        s.helpers.store(s.threads);
        std::atexit(stop_helpers);
        for (int n = s.threads; n > 0; n--) std::thread(thread_main).detach();
    }
    return true;
}

/* The table that a render call of the occlusion volumes sees: the entries of the game and those of the lists before it, in order. */
std::vector<uint8_t> gather(const uint8_t* entries, uint32_t have, uint32_t first, uint32_t end) {
    State& s = state();
    std::vector<uint8_t> all;
    uint32_t from = 0;
    /* A new table is empty: what the old one had, and what the lists before it registered, is gone with it. */
    const auto anew = [&] {
        all.clear();
        from = 0;
    };
    const auto own = [&](uint32_t to) {
        if (to < from) anew();
        all.insert(all.end(), entries + from * kOcclusionEntry, entries + to * kOcclusionEntry);
        from = to;
    };
    for (uint32_t n = first; n < end; n++) {
        const Job& job = s.jobs[n];
        if (job.old_table) {
            anew();
            continue;
        }
        own(job.occlusion_from);
        all.insert(all.end(), job.occlusion.begin(), job.occlusion.end());
    }
    own(have);
    if (all.size() > kOcclusionMax * kOcclusionEntry) all.resize(kOcclusionMax * kOcclusionEntry);
    return all;
}
void put_table(uint8_t* table, const std::vector<uint8_t>& all) {
    memcpy(table + 4u, all.data(), all.size());
    store(table, kOcclusionCount, static_cast<uint32_t>(all.size() / kOcclusionEntry));
}
/* Before the copy of the render call: the lists before it must be ready, or finished by the main thread. */
bool take_volumes(Job& job) {
    State& s = state();
    if (job.first == job.index) return true;
    for (uint32_t n = job.first; n < job.index; n++) {
        while (s.jobs[n].state.load(std::memory_order_acquire) == 1) _mm_pause();
        if (s.jobs[n].state.load(std::memory_order_acquire) == 3) return false; /* not known yet */
    }
    put_table(job.frame.base[1] + kOcclusion, gather(job.table.data() + 4u, load(job.table.data(), kOcclusionCount), job.first, job.index));
    return true;
}

uint32_t object_count(ppu_context* ctx);
/* The copy, on any thread. The page map must be ready. */
/* The commands of the place are complete: the word that held the reader becomes a word without effect. */
void release(const Job& job) {
    std::atomic_thread_fence(std::memory_order_release);
    store(vm_base, job.slot, 0);
    /* The title submits parts of a frame early: the reader can stand at this word already. */
    std::atomic_thread_fence(std::memory_order_seq_cst);
    if (cellGcm_fifo_get() == job.offset) cellGcm_put_kick();
}

void run_copy(Job& job, bool unbind) {
    const Clock::time_point t0 = Clock::now();
    const unsigned saved = _mm_getcsr();
    _mm_setcsr(job.csr);
    ppu_context* c = &job.frame.context;
    const KeepActive keep;   /* the main thread runs copies too */
    int result = 2;
    try {
        if (job.visible.owner) {
            for (int i = 0; !job.visible.done(); i++) {
                for (int n = 0; n < 16; n++) _mm_pause();
                if (i > 2000) std::this_thread::yield();
            }
            job.objects = object_count(&job.entry);
        }
        if (job.kind == kOcclusionKind && !take_volumes(job)) throw Miss{0};
        find(kKinds[job.kind].address)(c);
        drain(c);
        if (unbind) {
            const uint32_t technique = job.own(job.system + 0x24u);
            if (technique) {
                c->gpr[1] = job.entry.gpr[1] - 0x100;
                c->gpr[2] = job.entry.gpr[2];
                c->gpr[3] = technique;
                find(kUnbind)(c);
                drain(c);
                lw_write32(c, job.system + 0x24u, 0);
            }
        }
        job.used = job.own(kCommands + 8u);
        job.occlusion.clear();
        if (job.kind < kLists) {
            const uint8_t* own = job.frame.base[1] + kOcclusion;
            job.occlusion.assign(own + 4u + job.occlusion_from * kOcclusionEntry, own + 4u + load(own, kOcclusionCount) * kOcclusionEntry);
        }
        if (unbind) {
            if (job.own(job.system + 0x360u) != job.cull) {
                store(vm_base, job.used, 0x00041830u); /* NV4097_SET_CULL_FACE */
                store(vm_base, job.used + 4u, job.cull);
                job.used += 8u;
            }
        }
    } catch (const Miss& miss) {
        g_trampoline_fn = nullptr;
        job.missed = miss.address;
        result = 3;
    } catch (const std::exception& error) { /* an error in a thread of its own would end the game: the main thread runs the list */
        g_trampoline_fn = nullptr;
        fprintf(stderr, "[listw] a copy of the %s list stopped: %s\n", kKinds[job.kind].name, error.what());
        job.missed = 0;
        result = 3;
    }
    _mm_setcsr(saved);
    job.time = micros(t0, Clock::now());
    if (unbind && result == 2) {
        store(vm_base, job.used, 0x20000000u | job.back);
        release(job);
    }
    job.state.store(result, std::memory_order_release);
}

/* The next copy that no thread has yet. */
bool take_copy() {
    State& s = state();
    uint32_t n = s.taken.load();
    if (n == s.queued.load() || !s.taken.compare_exchange_strong(n, n + 1u)) return false;
    run_copy(*s.order[n % kSlots].load(), true);
    return true;
}

void thread_main() {
    State& s = state();
    while (!s.stop.load()) {
        for (Clock::time_point t0 = Clock::now(); s.taken.load() == s.queued.load() && micros(t0, Clock::now()) < kSpinMicros;)
            for (int i = 0; i < 32; i++) _mm_pause();
        if (s.taken.load() == s.queued.load()) {
            std::unique_lock<std::mutex> guard(s.lock);
            s.sleeping++;
            s.wake.wait(guard, [&] { return s.stop.load() || s.taken.load() != s.queued.load(); });
            s.sleeping--;
        }
        if (!s.stop.load()) take_copy();
    }
    s.helpers--;
}

uint32_t system_of(ppu_context* ctx, uint32_t kind) {
    /* A list has its RenderSystem at +4, the command executor of the render call at +8. */
    return load(vm_base, kind == kOcclusionKind ? static_cast<uint32_t>(ctx->gpr[4]) + 8u : static_cast<uint32_t>(ctx->gpr[3]) + 4u);
}
void prepare(Job& job, ppu_context* ctx, uint32_t kind, uint32_t region, uint32_t number) {
    State& s = state();
    job.clear();
    job.kind = kind;
    job.slot = kArena + (region * kSlots + number) * kSlotSize;
    job.system = system_of(ctx, kind);
    job.first = s.merged;
    job.index = number;
    job.occlusion_from = load(vm_base, kOcclusion + kOcclusionCount);
    job.old_table = !load(vm_base, kOcclusionManager);
    job.table.assign(vm_base + kOcclusion, vm_base + kOcclusion + kOcclusionCount + 4u);
    job.csr = _mm_getcsr();
    job.cull = load(vm_base, job.system + 0x360u);
    job.entry = *ctx;
    job.frame.context = *ctx;
    memset(job.frame.pages + (job.slot >> 12), 2, kSlotSize >> 12);
    for (uint32_t page = static_cast<uint32_t>(ctx->gpr[1]) >> 12; page < kStackTop >> 12; page++) job.claim(page);
    job.claim(kCommands >> 12);
    job.claim(job.system >> 12);
    job.claim((job.system + kRenderSystem) >> 12);
    for (uint32_t page : kStatics) job.claim(page);
    uint8_t* own = job.frame.base[1];
    store(own, kCommands, job.slot);
    store(own, kCommands + 4u, job.slot + kSlotSize - 64u);
    store(own, kCommands + 8u, job.slot + 4u);
}

/* Counts a copy that stopped, and names each function outside of the set once.
 * Volumes that wait for such a copy stop without a name. */
void note_stop(const Job& job) {
    State& s = state();
    s.stopped++;
    if (!job.missed) return;
    for (uint32_t known : s.missed) if (known == job.missed) return;
    s.missed.push_back(job.missed);
    fprintf(stderr, "[listw] outside of the set: %08X\n", job.missed);
}

void wait_visible(ppu_context* ctx) {
    ppu_context c = *ctx;
    c.gpr[1] -= 0x100;
    c.gpr[3] = load(vm_base, load(vm_base, static_cast<uint32_t>(ctx->gpr[3]) + 0x58u));
    const KeepActive keep;
    func_0087D278(&c);
    drain(&c);
}
/* The visibility job of the list while it still runs. */
Visible visible_job(ppu_context* ctx) {
    Visible visible;
    const uint32_t thread = load(vm_base, load(vm_base, static_cast<uint32_t>(ctx->gpr[3]) + 0x58u));
    if (load(vm_base, thread + 0x20u) != 1u) return visible;
    const uint32_t queue = load(vm_base, thread + 0x3Cu);
    if (!queue) return visible;
    visible.marker = Visible::half(thread + 0x38u);
    visible.owner = load(vm_base, queue + 4u);
    if (visible.owner && visible.done()) visible.owner = 0;
    return visible;
}
void unbind_current(ppu_context* ctx, uint32_t system) {
    const uint32_t technique = load(vm_base, system + 0x24u);
    if (!technique) return;
    ppu_context c = *ctx;
    c.gpr[1] -= 0x100;
    c.gpr[3] = technique;
    const KeepActive keep;
    func_007BC87C(&c);
    drain(&c);
    store(vm_base, system + 0x24u, 0);
}

uint32_t object_count(ppu_context* ctx) {
    const uint32_t list = load(vm_base, load(vm_base, static_cast<uint32_t>(ctx->gpr[3]) + 0x58u) + 0x1Cu + 0xCu);
    return load(vm_base, list + 0x10u) + load(vm_base, list + 0x18u);
}

/* RenderSystemATG skips a stream, index buffer or texture that it set last. */
void forget_bindings(uint32_t system) { memset(vm_base + system + 0x2C4u, 0, 0x358u - 0x2C4u); }

void compare(ppu_context* ctx, uint32_t kind) {
    State& s = state();
    Job& job = s.jobs[0];
    if (kind < kLists) wait_visible(ctx);
    prepare(job, ctx, kind, 0, 0);
    run_copy(job, false);
    const uint32_t from = load(vm_base, kCommands + 8u);
    const Clock::time_point t0 = Clock::now();
    kKinds[kind].original(ctx);
    drain(ctx);
    s.game_time[kind] += micros(t0, Clock::now());
    s.runs[kind]++;
    if (job.state.load() == 3) {
        note_stop(job);
        return;
    }
    s.copy_time[kind] += job.time;
    const uint32_t to = load(vm_base, kCommands + 8u), size = to - from, copy = job.used - job.slot - 4u;
    static int shown;
    bool wrong = false;
    if (size != copy) {
        wrong = true;
        if (shown++ < 40) fprintf(stderr, "[listw] WRONG %s: %u command bytes, the copy has %u\n", kKinds[kind].name, size, copy);
    }
    for (uint32_t i = 0; i < size && i < copy; i += 4)
        if (memcmp(vm_base + from + i, vm_base + job.slot + 4u + i, 4)) {
            wrong = true;
            if (shown++ < 40) fprintf(stderr, "[listw] WRONG %s: command word %u of %u is %08X, the copy has %08X\n", kKinds[kind].name, i / 4, size / 4, load(vm_base, from + i), load(vm_base, job.slot + 4u + i));
            break;
        }
    s.words[kind] += size / 4;
    for (uint32_t page : job.claimed) {
        const uint32_t ea = page << 12;
        if (page == kCommands >> 12 || (ea >= kStackTop - 0x100000u && ea < kStackTop)) continue;
        s.pages[kind]++;
        const uint8_t* own = job.frame.base[1] + ea;
        if (!memcmp(own, vm_base + ea, 4096)) continue;
        wrong = true;
        for (uint32_t i = 0; i < 4096; i += 4)
            if (memcmp(own + i, vm_base + ea + i, 4)) {
                if (shown++ < 40) fprintf(stderr, "[listw] WRONG %s: 0x%08X is %08X, the copy has %08X\n", kKinds[kind].name, ea + i, load(vm_base, ea + i), load(own, i));
                break;
            }
    }
    s.wrong[kind] += wrong;
}

/* Mode 1: the pages that the lists used so far, those with a mark, and those
 * whose loads have another route in the lifted code that the copy does not
 * follow (ppu_fastmem.h: an alias). The last number must be 0. */
void report_routes() {
#ifdef PPU_FM_K_READ
    uint32_t marks = 0, routed = 0, first = 0;
    for (uint32_t page : state().used) {
        const bool mark = marked(page);
        marks += mark;
        if (((ppu_fm_kind[page] & PPU_FM_K_ALIAS) || (!mark && (ppu_fm_kind[page] & PPU_FM_K_READ))) && !routed++) first = page;
    }
    fprintf(stderr, "[listw] pages=%zu marked=%u with another route=%u first=%05X\n", state().used.size(), marks, routed, first);
#endif
}

/* The game's list for a copy that stopped: its state of the start of the list
 * comes back for the time of the call. */
void run_original(Job& job) {
    note_stop(job);
    const uint32_t stack = static_cast<uint32_t>(job.entry.gpr[1]);
    uint8_t commands[16];
    std::vector<uint8_t> system(vm_base + job.system, vm_base + job.system + kRenderSystem);
    std::vector<uint8_t> frames(vm_base + kStackTop - kStackSave, vm_base + kStackTop);
    memcpy(commands, vm_base + kCommands, 16);
    unbind_current(&job.entry, job.system);
    memcpy(vm_base + job.system, job.system_copy.data(), kRenderSystem);
    memcpy(vm_base + stack, job.stack_copy.data(), job.stack_copy.size());
    store(vm_base, kCommands, job.slot);
    store(vm_base, kCommands + 4u, job.slot + kSlotSize - 64u);
    store(vm_base, kCommands + 8u, job.slot + 4u);
    std::vector<uint8_t> table(vm_base + kOcclusion, vm_base + kOcclusion + kOcclusionCount + 4u);
    if (job.kind == kOcclusionKind) put_table(vm_base + kOcclusion, gather(job.table.data() + 4u, load(job.table.data(), kOcclusionCount), job.first, job.index));
    else store(vm_base, kOcclusion + kOcclusionCount, 0);
    ppu_context c = job.entry;
    const KeepActive keep;
    kKinds[job.kind].original(&c);
    drain(&c);
    job.occlusion.assign(vm_base + kOcclusion + 4u, vm_base + kOcclusion + 4u + load(vm_base, kOcclusion + kOcclusionCount) * kOcclusionEntry);
    memcpy(vm_base + kOcclusion, table.data(), table.size());
    unbind_current(&job.entry, job.system);
    uint32_t end = load(vm_base, kCommands + 8u);
    if (load(vm_base, job.system + 0x360u) != job.cull) {
        store(vm_base, end, 0x00041830u);
        store(vm_base, end + 4u, job.cull);
        end += 8u;
    }
    store(vm_base, end, 0x20000000u | job.back);
    memcpy(vm_base + kCommands, commands, 16);
    memcpy(vm_base + kStackTop - kStackSave, frames.data(), frames.size());
    memcpy(vm_base + job.system, system.data(), kRenderSystem);
    release(job);
}

void finish(Job& job) {
    State& s = state();
    /* The game's own wait for a visibility job that still ran at the start: the next
     * time that the game draws the list it must not find that job. */
    if (job.visible.owner) wait_visible(&job.entry);
    const Clock::time_point t0 = Clock::now();
    /* The main thread runs waiting copies itself, so few helpers are no loss. */
    while (job.state.load(std::memory_order_acquire) == 1)
        if (!take_copy()) _mm_pause();
    s.wait_time += micros(t0, Clock::now());
    if (s.mode == 4 && job.state.load() == 2) {
        const Job& check = s.checks[&job - s.jobs];
        const uint32_t size = check.used - check.slot, words = size / 4;
        uint32_t i = 1;
        const uint32_t mine = (job.used - job.slot) / 4, most = mine < words ? mine : words;
        while (i < most && !memcmp(vm_base + job.slot + i * 4u, vm_base + check.slot + i * 4u, 4)) i++;
        if (check.state.load() == 2 && (i < words || job.used - job.slot != size)) {
            static int shown;
            s.wrong[job.kind]++;
            if (shown++ < 40) fprintf(stderr, "[listw] WRONG parallel %s: %u words, at rest %u; word %u is %08X, at rest %08X\n", kKinds[job.kind].name, (job.used - job.slot) / 4, words, i, load(vm_base, job.slot + i * 4u), load(vm_base, check.slot + i * 4u));
        }
    }
    if (job.state.load() == 3) run_original(job);
    else {
        s.copy_time[job.kind] += job.time;
        s.words[job.kind] += (job.used - job.slot) / 4;
    }
    if (job.visible.owner && object_count(&job.entry) != job.objects) {
        static int shown;
        if (shown++ < 20) fprintf(stderr, "[listw] WRONG late %s: %u objects, at rest %u\n", kKinds[job.kind].name, job.objects, object_count(&job.entry));
    }
    s.runs[job.kind]++;
    job.finished = true;
    job.state.store(0);
}

/* The occlusion volumes of the lists so far go into the game's table, in the order of the lists. */
void merge_occlusion() {
    State& s = state();
    if (s.merged == s.count) return;
    put_table(vm_base + kOcclusion, gather(vm_base + kOcclusion + 4u, load(vm_base, kOcclusion + kOcclusionCount), s.merged, s.count));
    s.merged = s.count;
}
void finish_all() {
    State& s = state();
    for (uint32_t n = 0; n < s.count; n++)
        if (!s.jobs[n].finished) finish(s.jobs[n]);
    merge_occlusion();
}

bool start(ppu_context* ctx, uint32_t kind) {
    State& s = state();
    const uint32_t current = load(vm_base, kCommands + 8u);
    if (s.count == kSlots || current + 0x1000u > load(vm_base, kCommands + 4u)) return false;
    /* While the visibility job runs, the number of objects is not known: the helper waits for it. */
    Visible visible;
    if (kind < kLists) {
        if (s.late && s.mode == 3) visible = visible_job(ctx);
        if (!visible.owner) {
            wait_visible(ctx);
            if (object_count(ctx) < s.minimum) return false;
        }
        s.late_starts += visible.owner != 0;
    }
    const Clock::time_point t0 = Clock::now();
    Job& job = s.jobs[s.count];
    const uint32_t system = system_of(ctx, kind);
    unbind_current(ctx, system);
    forget_bindings(system);
    if (s.mode == 4) {
        Job& check = s.checks[s.count];
        prepare(check, ctx, kind, kFrames, s.count);
        run_copy(check, true);
    }
    prepare(job, ctx, kind, s.frame % kFrames, s.count);
    job.visible = visible;
    const uint32_t stack = static_cast<uint32_t>(ctx->gpr[1]);
    job.system_copy.assign(vm_base + job.system, vm_base + job.system + kRenderSystem);
    job.stack_copy.assign(vm_base + stack, vm_base + kStackTop);
    const uint32_t from = load(vm_base, kCommands + 8u);
    const uint32_t offset = s.io + (job.slot - kArena);
    cellGcmAddressToOffset(from + 4u, reinterpret_cast<uint32_t*>(static_cast<uintptr_t>(s.scratch)));
    job.back = load(vm_base, s.scratch);
    job.offset = offset;
    job.finished = false;
    store(vm_base, job.slot, 0x20000000u | offset);
    store(vm_base, from, 0x20000000u | offset);
    store(vm_base, kCommands + 8u, from + 4u);
    job.state.store(1, std::memory_order_release);
    s.count++;
    __atomic_store_n(&list_worker_active, s.base + s.count, __ATOMIC_RELAXED);
    s.order[s.queued.load() % kSlots].store(&job);
    s.queued++;
    if (s.sleeping.load()) {
        std::lock_guard<std::mutex> guard(s.lock);
        s.wake.notify_one();
    }
    s.start_time += micros(t0, Clock::now());
    if (s.mode == 2) while (job.state.load(std::memory_order_acquire) == 1) _mm_pause();
    return true;
}

const uint8_t* keep_page(uint32_t page) {
    State& s = state();
    if (s.old_count == s.old_pages.size()) s.old_pages.emplace_back(new uint8_t[4096]);
    uint8_t* to = s.old_pages[s.old_count++].get();
    memcpy(to, guest_page(page), 4096);
    return to;
}

void list(ppu_context* ctx, uint32_t kind) {
    main_thread = true;
    State& s = state();
    if (s.mode && (s.lists >> kind & 1) && open()) {
        if (s.mode == 1) { compare(ctx, kind); return; }
        if (start(ctx, kind)) return;
    }
    kKinds[kind].original(ctx);
}
} // namespace

/* Main thread, before a store to state of the techniques. Some of the guarded functions, such as the release of a
 * resource, can run on another thread too. Such a store has no order with the lists in the game either, and the lists
 * of pages here belong to the main thread. */
void list_worker_share(uint32_t page) {
    if (!main_thread) return;
    State& s = state();
    const uint32_t seen = list_worker_seen[page];
    __atomic_store_n(&list_worker_seen[page], list_worker_active, __ATOMIC_RELAXED); /* list_worker_guard.h: other threads can read both */
    if (page >= (kStackTop - 0x100000u) >> 12 && page < kStackTop >> 12) return;
    if (page >= load(vm_base, kCommands) >> 12 && page <= load(vm_base, kCommands + 4u) >> 12) return;
    const uint8_t* before = nullptr;
    for (uint32_t n = seen > s.base ? seen - s.base : 0; n < s.count; n++) {
        Job& job = s.jobs[n];
        if (job.state.load(std::memory_order_acquire) != 1) continue;
        uint8_t held = __atomic_load_n(&job.frame.pages[page], __ATOMIC_ACQUIRE);
        if (held == 0) {
            if (job.old[page]) continue;
            if (!before) before = keep_page(page);
            __atomic_store_n(&job.old[page], before, __ATOMIC_SEQ_CST);
            job.passed.push_back(page);
            s.passes++;
            held = __atomic_load_n(&job.frame.pages[page], __ATOMIC_SEQ_CST);
        }
        /* The worker copies this page right now: the store has to wait. */
        if (held == 4) while (__atomic_load_n(&job.frame.pages[page], __ATOMIC_ACQUIRE) == 4) _mm_pause();
        if ((held & 24u) && job.copy(page)) { job.shared.push_back(page); s.shares++; }
    }
}
void list_worker_claim(ppu_context* ctx, uint32_t page) { reinterpret_cast<Job*>(ctx)->claim(page); }
void list_worker_use(ppu_context* ctx, uint32_t ea, size_t size) { reinterpret_cast<Job*>(ctx)->use(ea, size); }
void list_worker_miss(ppu_context*, uint32_t address) { throw Miss{address}; }
void list_worker_indirect(ppu_context* ctx) {
    void (*function)(ppu_context*) = find(static_cast<uint32_t>(ctx->ctr));
    if (!function) throw Miss{static_cast<uint32_t>(ctx->ctr)};
    function(ctx);
    drain(ctx);
}

void motorstorm_shadow_objects(ppu_context* ctx) { list(ctx, 0); }
void motorstorm_world_objects(ppu_context* ctx) { list(ctx, 1); }
void motorstorm_occlusion_render(ppu_context* ctx) {
    State& s = state();
    if (s.mode == 1 && s.opened && !s.failed && (s.lists & 4)) { compare(ctx, kOcclusionKind); return; }
    if (s.mode > 1 && s.merged < s.count) {
        const uint32_t system = system_of(ctx, kOcclusionKind);
        if ((s.lists & 4) && start(ctx, kOcclusionKind)) {
            /* What the call leaves behind: an empty table and stencil mode 4, value 0 (SetStencilMode skips a mode that it set last). */
            store(vm_base, kOcclusion + kOcclusionCount, 0);
            store(vm_base, system + 0x398u, 4);
            store(vm_base, system + 0x39Cu, 0);
            s.merged = s.count;
            return;
        }
        const Clock::time_point t0 = Clock::now();
        finish_all();
        s.merge_time += micros(t0, Clock::now());
    }
    game_original_occlusion_render(ctx);
}

/* Before the game starts a frame (frame_time.cpp). It does not submit every frame.
 * The start of the next one starts the counters of the job queue again
 * (evo::kernel::frameStart 0x673918): a helper that waits for a visibility job and
 * did not look before that would wait forever. The game also changes and frees the
 * objects that the lists still read. */
void list_worker_frame_start() {
    State& s = state();
    if (s.mode && s.count) finish_all();
}

/* Before the main thread submits the frame (frame_submit.cpp). */
void list_worker_join() {
    State& s = state();
    if (!s.mode) return;
    finish_all();
    find_marks();
    s.base += s.count;
    s.count = s.merged = s.old_count = 0;
    __atomic_store_n(&list_worker_active, 0u, __ATOMIC_RELAXED);
    s.frame++;
    s.frames++;
    const Clock::time_point now = Clock::now();
    if (micros(s.last, now) < kReportMicros) return;
    for (uint32_t k = 0; k < kKindCount; k++)
        if (s.runs[k])
            fprintf(stderr, "[listw] %s runs=%u wrong=%u words=%llu pages=%llu copy_us=%.0f game_us=%.0f\n", kKinds[k].name, s.runs[k], s.wrong[k],
                    static_cast<unsigned long long>(s.words[k] / s.runs[k]), static_cast<unsigned long long>(s.pages[k] / s.runs[k]), s.copy_time[k] / s.runs[k], s.game_time[k] / s.runs[k]);
    if (s.runs[0] + s.runs[1])
        fprintf(stderr, "[listw] frames=%u stopped=%u start_us=%.0f wait_us=%.0f merge_us=%.0f shares=%u passes=%u late=%u\n", s.frames, s.stopped, s.start_time / s.frames, s.wait_time / s.frames, s.merge_time / s.frames, s.shares / s.frames, s.passes / s.frames, s.late_starts);
    if (s.mode == 1 && s.opened && !s.failed) report_routes();
    s.last = now;
    s.frames = s.stopped = s.shares = s.passes = s.late_starts = 0;
    s.start_time = s.wait_time = s.merge_time = 0;
    for (uint32_t k = 0; k < kKindCount; k++) { s.runs[k] = 0; s.copy_time[k] = s.game_time[k] = 0; s.words[k] = s.pages[k] = 0; }
}
