/* Authored client and renderer model for the stale CPU surface read. The D3D12
 * GPU model and the scenario helpers are the ones of the surface prefetch
 * fixture; the checker inserts both at their marks. The production coherent
 * path, surface prefetch, view publishers, request fast path and stale serve
 * are injected unchanged.
 *
 * A client thread serves a stale read only when the bytes of the read belong
 * to one stale-listed surface that holds a completed copy. The bytes are
 * those of the last completed copy. Every other read takes the queued path,
 * which waits for the current frame. */
#include <stddef.h>
/* Threads without <windows.h>: its typedefs conflict with the GPU model. */
#ifdef _WIN32
__declspec(dllimport) void *CreateThread(void *attributes, size_t stack_size,
                                         unsigned long (*start)(void *), void *parameter,
                                         unsigned long flags, unsigned long *identifier);
__declspec(dllimport) void Sleep(unsigned long milliseconds);
#else
#include <pthread.h>
#include <sched.h>
#endif
static const char *fixture_stale_env;
/* PREFETCH_MODEL */
#include "ps3emu/guest_read_sync.h"
#include "rsx_read_sync_memo.h"

static int s_cpu_surface_recording;
typedef struct {
  u32 cpu_address[4], cpu_pitch[4];
  unsigned rt_fmt;
} D3D12DrawRecord;
/* The bind of the production tail marks the last coherent read (our branch).
 * The model owns the memo; no test reads it. */
static rsx_read_sync_memo s_cpu_surface_mark_memo;
/* The replay helper is off here: check_rsx_replay_thread.py has its rules. */
#define replay_join() ((void)0)
/* PRODUCTION_REGION */
/* PRODUCTION_TAIL */
/* PRODUCTION_PENDING */
/* PREFETCH_HELPERS */

/* The queue state of the request path is not part of this model. Name it, so
 * that a build with -Werror accepts the production block. */
static void name_queue_state(void) {
  (void)s_cpu_surface_lock;
  (void)s_cpu_surface_head;
  (void)s_cpu_surface_tail;
  (void)s_cpu_surface_live;
  (void)s_cpu_surface_prompt;
}

/* ---- Roles ---- */
#define CLIENT 7u
#define OLD 0xA5u /* guest bytes before any copy */
static void fail(const char *message) {
  fprintf(stderr, "FAIL: %s\n", message);
  exit(1);
}
/* The init of the production region reads both lists, then creates the
 * objects of their union. The coherent copy list comes first, as in the
 * init of the file. */
static void boot_stale(const char *prefetch, const char *stale) {
  s_d3d.device = &s_device;
  s_d3d.cmd_queue = &s_queue;
  s_d3d.device->lpVtbl->CreateCommandAllocator(s_d3d.device, 0,
                                               &IID_ID3D12CommandAllocator,
                                               (void **)&s_cpu_surface_alloc);
  s_d3d.device->lpVtbl->CreateCommandList(
      s_d3d.device, 0, 0, s_cpu_surface_alloc, NULL,
      &IID_ID3D12GraphicsCommandList, (void **)&s_cpu_surface_list);
  s_cpu_surface_list->lpVtbl->Close(s_cpu_surface_list);
  s_d3d.device->lpVtbl->CreateFence(s_d3d.device, 0, 0, &IID_ID3D12Fence,
                                    (void **)&s_cpu_surface_fence);
  s_cpu_surface_event = CreateEventA(NULL, FALSE, FALSE, NULL);
  fixture_prefetch_env = prefetch;
  fixture_stale_env = stale;
  cpu_surface_prefetch_init();
}
/* The renderer binds a 4x2 surface (pitch 32, 8 bytes a pixel) at address. */
static OffRT *bind_surface(int slot, u32 off, u32 address) {
  OffRT *r = surface(slot, off, address);
  D3D12DrawRecord draw;
  memset(&draw, 0, sizeof draw);
  draw.cpu_address[0] = address;
  draw.cpu_pitch[0] = 32;
  draw.rt_fmt = 11;
  cpu_surface_bind(slot, &draw, 0);
  return r;
}
/* The renderer binds slot again at 0x1000 with another pitch. */
static void rebind(int slot, u32 pitch) {
  D3D12DrawRecord draw;
  memset(&draw, 0, sizeof draw);
  draw.cpu_address[0] = 0x1000;
  draw.cpu_pitch[0] = pitch;
  draw.rt_fmt = 11;
  cpu_surface_bind(slot, &draw, 0);
}
/* A recorded draw wrote r. */
static void record_write(OffRT *r, unsigned char value) {
  Op op = {OP_WRITE, NULL, r->res, 0, value, NULL, 0};
  gpu_push(op);
  int secondary[3] = {-1, -1, -1};
  cpu_surface_written((int)(r - s_d3d.off_rt), secondary);
}
/* A recorded draw wrote r. The batch is submitted. */
static void write(OffRT *r, unsigned char value) {
  record_write(r, value);
  cpu_surface_prefetch_refresh();
}
/* The renderer serves a queued read. */
static void serve(u32 address, u32 bytes) { cpu_surface_read(address, bytes); }
static u64 view_count(void) {
  return cpu_surface_view_load(&s_cpu_surface_views) >> CPU_SURFACE_VIEW_COUNT;
}
static u64 held_flag(int index) {
  return cpu_surface_view_load(&cpu_surface_view_entry(index)->held);
}
static u64 stale_flag(int index) {
  return cpu_surface_view_load(&cpu_surface_view_entry(index)->stale);
}
#define EXPECT_STATE(index, address, bytes, state)                                              \
  do {                                                                                          \
    const CpuSurfaceView *view_ = cpu_surface_view_entry(index);                                 \
    REQUIRE(view_ && cpu_surface_view_probe(view_, address, bytes) == (state),                   \
             "view " #index " is not " #state);                                                   \
  } while (0)

/* ---- The client reads ---- */
/* A client read that the stale path must serve. hits: 1 when the surface is
 * current, else 0. The line meets the profile record of the read. */
static void client_served(u32 address, u32 bytes, int hits, const char *what) {
  if (!cpu_surface_stale_request(address, bytes, CLIENT)) {
    fprintf(stderr, "FAIL: a client read was not served stale: %s\n", what);
    exit(1);
  }
  printf("STALE address=%08X bytes=%u hits=%d\n", address, bytes, hits);
}
/* A client read that must take the queued path. */
static void client_queued(u32 address, u32 bytes, const char *what) {
  if (cpu_surface_stale_request(address, bytes, CLIENT)) {
    fprintf(stderr, "FAIL: a client read was served stale: %s\n", what);
    exit(1);
  }
}
/* The current read of the request fast path. */
static void fast_served(u32 address, u32 bytes, const char *what) {
  if (!cpu_surface_fast_request(address, bytes, CLIENT)) {
    fprintf(stderr, "FAIL: a client read was not served current: %s\n", what);
    exit(1);
  }
  printf("FAST address=%08X bytes=%u hits=1\n", address, bytes);
}
static void fast_queued(u32 address, u32 bytes, const char *what) {
  if (cpu_surface_fast_request(address, bytes, CLIENT)) {
    fprintf(stderr, "FAIL: a client read was served current: %s\n", what);
    exit(1);
  }
}

/* ---- Two threads: the renderer changes a view, a client reads it ---- */
#ifdef _WIN32
static unsigned long thread_entry(void *body) {
  (*(void (*)(void))body)();
  return 0;
}
static int start_thread(void (*body)(void)) {
  /* The thread handle ends with the process. */
  return CreateThread(NULL, 0, thread_entry, body, 0, NULL) != NULL;
}
static void yield_cpu(void) { Sleep(0); }
#else
static void *thread_entry(void *body) {
  (*(void (*)(void))body)();
  return NULL;
}
static int start_thread(void (*body)(void)) {
  pthread_t thread;
  if (pthread_create(&thread, NULL, thread_entry, body))
    return 0;
  pthread_detach(thread);
  return 1;
}
static void yield_cpu(void) { sched_yield(); }
#endif

#define STRESS_ITERATIONS 4000000ull
static atomic_int stress_writer_done, stress_reader_done;
static atomic_ullong stress_probes[4];
/* The view of a listed surface alternates between a range that holds the
 * probe address and no completed copy, and a current range away from it
 * that holds one. The client must read the range and the copy state of one
 * version: a mix of the two versions is a stale read that must not pass. */
static void stress_writer(void) {
  OffRT *r = &s_d3d.off_rt[1];
  for (u64 i = 0; i < STRESS_ITERATIONS; i++) {
    r->cpu_address = 0x1000;
    r->gpu_generation = 1;
    r->cpu_generation = 0;
    cpu_surface_view_update(r);
    r->cpu_address = 0x3000;
    r->gpu_generation = 5;
    r->cpu_generation = 5;
    cpu_surface_view_update(r);
  }
  atomic_store_explicit(&stress_writer_done, 1, memory_order_release);
}
static void stress_reader(void) {
  while (!atomic_load_explicit(&stress_writer_done, memory_order_acquire)) {
    CpuSurfaceView *v = cpu_surface_view_entry(1);
    if (!v)
      continue;
    stress_probes[cpu_surface_view_probe(v, 0x1020, 4)]++;
    if (cpu_surface_stale_request(0x1020, 4, CLIENT))
      fail("a client read was served stale while the renderer changed the view");
  }
  atomic_store_explicit(&stress_reader_done, 1, memory_order_release);
}
static void wait_for(atomic_int *flag) {
  while (!atomic_load_explicit(flag, memory_order_acquire))
    yield_cpu();
}
static void stress(void) {
  /* Start from the writer's view without a copy: it holds the probe address.
   * The first listed surface retired above, the third is away from it. */
  OffRT *r = &s_d3d.off_rt[1];
  r->cpu_address = 0x1000;
  r->gpu_generation = 1;
  r->cpu_generation = 0;
  cpu_surface_view_update(r);
  REQUIRE(cpu_surface_view_probe(cpu_surface_view_entry(1), 0x1020, 4) == CPU_SURFACE_VIEW_PENDING,
          "the stress starts from a view without a copy");
  REQUIRE(start_thread(stress_writer), "renderer thread");
  REQUIRE(start_thread(stress_reader), "client thread");
  wait_for(&stress_writer_done);
  wait_for(&stress_reader_done);
  u64 probes = 0;
  for (int i = 0; i < 4; i++)
    probes += atomic_load(&stress_probes[i]);
  REQUIRE(probes >= 1000, "the client read ran beside the renderer");
  printf("STRESS iterations=%llu probes=%llu pending=%llu clear=%llu changing=%llu\n",
         (unsigned long long)STRESS_ITERATIONS, (unsigned long long)probes,
         (unsigned long long)atomic_load(&stress_probes[CPU_SURFACE_VIEW_PENDING]),
         (unsigned long long)atomic_load(&stress_probes[CPU_SURFACE_VIEW_CLEAR]),
         (unsigned long long)atomic_load(&stress_probes[CPU_SURFACE_VIEW_CHANGING]));
}

/* ---- One process per mode ---- */
/* RSX_CPU_SURFACE_STALE is empty: every read waits for the current frame,
 * with the prefetch list on or off. */
static int switch_off(const char *prefetch) {
  boot(prefetch);
  REQUIRE(!s_cpu_surface_stale_count, "the stale list is empty");
  const u32 inside = 0x1020;
  OffRT *a = bind_surface(0, 0x1F00, 0x1000);
  write(a, 0x11);
  client_queued(inside, 4, "the first read of a surface");
  serve(inside, 4);
  REQUIRE(host_waits == 2 && vm_base[inside] == 0x11, "the first read takes a coherent copy");
  write(a, 0x22);
  client_queued(inside, 4, "a surface with a completed copy and no stale list");
  unsigned waits = host_waits, copies = coherent_copies();
  serve(inside, 4);
  REQUIRE(host_waits > waits && vm_base[inside] == 0x22, "the read waits for the current frame");
  REQUIRE(coherent_copies() == copies + (prefetch[0] ? 0u : 1u), "the current copy comes from the prefetch list or a coherent copy");
  puts("PASS: without the stale list a read waits for the current frame");
  return 0;
}
/* RSX_CPU_SURFACE_STALE=<stale> with RSX_CPU_SURFACE_PREFETCH=<prefetch>,
 * read as the init reads it. The pass line counts the entries: the stale
 * list shares the entries of the prefetch list. */
static int stale_config(const char *stale, const char *prefetch) {
  fixture_prefetch_env = prefetch;
  cpu_surface_prefetch_configure(prefetch);
  cpu_surface_stale_configure(stale);
  cpu_surface_stale_attach();
  unsigned listed = 0;
  for (unsigned i = 0; i < s_cpu_surface_prefetch_count; i++)
    listed += s_cpu_surface_prefetch[i].stale != 0;
  printf("PASS: entries=%u stale=%u\n", (unsigned)s_cpu_surface_prefetch_count, listed);
  return 0;
}

int main(int argc, char **argv) {
#ifdef _WIN32
  _set_abort_behavior(0, _WRITE_ABORT_MSG | _CALL_REPORTFAULT);
#endif
  static uint8_t memory[0x10000];
  vm_base = memory;
  memset(memory, OLD, sizeof memory);
  if (argc == 2 && !strcmp(argv[1], "switchoff-prefetch"))
    return switch_off("1F00");
  if (argc == 2 && !strcmp(argv[1], "switchoff-plain"))
    return switch_off("");
  if (argc == 4 && !strcmp(argv[1], "config"))
    return stale_config(argv[2], argv[3]);

  /* The stale list, read as the init reads it, beside an empty prefetch
   * list. */
  boot_stale("", "1F00");
  REQUIRE(s_cpu_surface_stale_count == 1 && s_cpu_surface_prefetch_count == 1,
          "the stale list made one prefetch entry");
  CpuSurfacePrefetch *e = entry0();
  REQUIRE(e->off == 0x1F00 && e->stale && !e->wanted, "the entry is the listed surface");
  s_cpu_surface_profile = 1;
  s_cpu_surface_profile_frequency = 1000;
  const u32 inside = 0x1020; /* row 1, column 0 of the surface at 0x1000 */

  REQUIRE(view_count() == 0, "no surface: no view");
  client_queued(inside, 4, "no surface is bound");
  OffRT *a = bind_surface(0, 0x1F00, 0x1000);
  OffRT *u = bind_surface(2, 0x5000, 0x3000);
  REQUIRE(stale_flag(0) == 1 && stale_flag(2) == 0, "the views name the listed surface only");
  EXPECT_STATE(0, inside, 4, CPU_SURFACE_VIEW_READY);
  REQUIRE(held_flag(0) == 0, "a bound surface holds no copy");

  /* 1. No completed copy: the read waits for the renderer. */
  write(a, 0x11);
  client_queued(inside, 4, "a listed surface without a completed copy");
  serve(inside, 4);
  REQUIRE(coherent_copies() == 1 && host_waits == 2 && vm_base[inside] == 0x11,
          "the first read takes a coherent copy and waits for it");
  EXPECT_STATE(0, inside, 4, CPU_SURFACE_VIEW_READY);
  REQUIRE(held_flag(0) == 1, "the view holds the completed copy");

  /* 2. The next frame: the read returns the completed copy at once, and the
   *    copy of the current frame is in flight. */
  write(a, 0x22);
  REQUIRE(prefetch_copies() == 1 && e->generation == 2 && gpu_executed < gpu_submitted,
          "the copy of the current frame is in flight");
  unsigned waits = host_waits;
  /* The renderer keeps the completed copy too. The note asks for the
   * current generation. */
  serve(inside, 4);
  REQUIRE(host_waits == waits && coherent_copies() == 1 && e->kept == 1 && vm_base[inside] == 0x11,
          "the renderer keeps the completed copy of a listed surface");
  REQUIRE(e->wanted == 1, "a kept read asks for the current generation");
  client_served(inside, 4, 0, "a listed surface one frame behind");
  REQUIRE(host_waits == waits && coherent_copies() == 1 && vm_base[inside] == 0x11,
          "the client thread did not wait and reads the completed copy");
  /* The refresh lands the completed copy. It does not wait for the GPU. */
  gpu_run();
  idle_batch();
  REQUIRE(e->landed == 1 && a->cpu_generation == 2 && vm_base[inside] == 0x22 && host_waits == waits,
          "the completed copy lands without a host wait");
  client_served(inside, 4, 1, "a listed surface that is current");
  REQUIRE(vm_base[inside] == 0x22, "a current surface reads its copy");

  /* The next frame: the stale read is one frame behind again. A copy in
   * flight does not land, and the refresh does not wait for it. */
  write(a, 0x33);
  REQUIRE(prefetch_copies() == 2 && e->generation == 3 && host_waits == waits,
          "the note asks for a copy of the current frame; the refresh does not wait");
  client_served(inside, 4, 0, "a listed surface one frame behind");
  REQUIRE(vm_base[inside] == 0x22, "the read returns the copy of the previous frame");
  idle_batch();
  REQUIRE(e->landed == 1 && host_waits == waits && vm_base[inside] == 0x22,
          "a copy in flight does not land, and the refresh does not wait");
  gpu_run();
  idle_batch();
  REQUIRE(e->landed == 2 && a->cpu_generation == 3 && vm_base[inside] == 0x33, "the copy of the frame lands");

  /* A recorded draw that targets the listed surface holds a current read.
   * A stale read claims no currency: it is served. */
  s_cpu_surface_fast = 1;
  cpu_surface_pending_add(a->cpu_address, a->cpu_pitch, 2);
  fast_queued(inside, 4, "a current read under a recorded draw");
  client_served(inside, 4, 1, "a stale read under a recorded draw");
  cpu_surface_batch_closed();cpu_surface_batch_submitted();
  fast_served(inside, 4, "a current read after the batch is submitted");
  s_cpu_surface_fast = 0;

  /* 3. A surface that is not on the list keeps the coherent read. */
  write(u, 0x44);
  client_queued(0x3020, 4, "an unlisted surface");
  unsigned before = host_waits;
  serve(0x3020, 4);
  REQUIRE(host_waits == before + 2 && vm_base[0x3020] == 0x44, "an unlisted surface takes a coherent copy");
  REQUIRE(held_flag(2) == 1 && stale_flag(2) == 0, "the view of the unlisted surface holds a copy and is not listed");
  write(u, 0x55);
  client_queued(0x3020, 4, "an unlisted surface with a completed copy");
  serve(0x3020, 4);
  REQUIRE(host_waits == before + 4 && vm_base[0x3020] == 0x55, "an unlisted surface waits for the current frame");

  /* A read that touches two listed surfaces takes the queued path. One that
   * ends where the second begins is served. */
  OffRT *b = bind_surface(1, 0x1F00, 0x1030);
  write(b, 0x66);
  client_queued(0x1050, 4, "the second listed surface holds no copy");
  serve(0x1050, 4);
  REQUIRE(vm_base[0x1050] == 0x66 && held_flag(1) == 1 && stale_flag(1) == 1,
          "the second listed surface holds a copy");
  client_queued(0x1030, 4, "a read that touches two listed surfaces");
  client_served(0x102C, 4, 1, "a read that ends where the second surface begins");

  /* 4. An older completed copy never replaces a newer coherent copy. */
  before = host_waits;
  gpu_run();
  idle_batch();
  REQUIRE(e->landed == 2 && e->generation == 3 && a->cpu_generation == 3 && host_waits == before,
          "nothing is owed to the guest copy");
  record_write(a, 0x44);
  cpu_surface_copy(a); /* as a queued read takes it */
  REQUIRE(a->cpu_generation == 4 && vm_base[inside] == 0x44, "generation 4 took a coherent copy");
  idle_batch();
  REQUIRE(e->landed == 2 && a->cpu_generation == 4 && vm_base[inside] == 0x44,
          "an older completed copy does not land");

  /* 5. A copy of another layout never lands. */
  gpu_run();
  idle_batch();
  client_served(inside, 4, 1, "a listed surface before its layout changes");
  write(a, 0x55); /* generation 5: the note asks for its copy */
  REQUIRE(prefetch_copies() == 4 && e->generation == 5, "the copy of generation 5 is in flight");
  gpu_run();
  rebind(0, 64); /* a pitch change: no completed copy in the new layout */
  REQUIRE(a->cpu_pitch == 64 && a->cpu_generation == 0 && held_flag(0) == 0, "the layout change drops the copy");
  client_queued(inside, 4, "a listed surface in a new layout");
  idle_batch();
  REQUIRE(a->cpu_generation == 0 && vm_base[inside] == 0x44, "a copy of another layout does not land");
  /* The guest copy of the old layout is back: the copy lands in its layout. */
  a->cpu_pitch = 32;
  a->cpu_generation = 4;
  cpu_surface_view_update(a);
  idle_batch();
  REQUIRE(e->landed == 3 && a->cpu_generation == 5 && vm_base[inside] == 0x55, "the copy lands in its layout");

  /* The table grows with the copy state of each view. */
  REQUIRE(cpu_surface_view_slot(16) == cpu_surface_view_entry(16) && view_count() == 32,
          "slot 16 grew the table to 32 entries");
  EXPECT_STATE(0, inside, 4, CPU_SURFACE_VIEW_READY);
  REQUIRE(held_flag(0) == 1 && stale_flag(0) == 1, "the copy state survived the growth");
  client_served(inside, 4, 1, "a listed surface after its table grew");

  /* A retired surface serves nothing. */
  cpu_surface_retire(a);
  EXPECT_STATE(0, inside, 4, CPU_SURFACE_VIEW_CLEAR);
  client_queued(inside, 4, "a retired listed surface");

  /* The invariant on two threads. */
  stress();
  s_cpu_surface_profile = 0;
  cpu_surface_stale_print();
  puts("PASS: a stale read serves the last completed copy of a listed surface only, every other read waits");
  return 0;
}
