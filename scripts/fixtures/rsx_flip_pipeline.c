/* Switches of the RSX flip pipeline against an authored GPU and queue model.
 *
 * The checker inserts at its marks:
 *   FLIP_MODEL_HEAD, FLIP_MODEL_TAIL  the D3D12 and Win32 model of
 *     scripts/fixtures/cpu_surface_prefetch.c, cut around its OffRT and
 *     s_d3d. This file defines both again, with the fields of the backend
 *     sites that the switches change.
 *   PRODUCTION_REGION   rsx_cpu_surface.inc, from CpuSurfaceRequest to
 *     cpu_surface_snapshot_trace.
 *   PRODUCTION_REST     rsx_cpu_surface.inc, from cpu_surface_unmark to the
 *     end of the file, without the client functions that queue a request. The
 *     client side of the queue is not under test; the scenario queues a
 *     request itself.
 *   PRODUCTION_CAPACITY submit_record_capacity of rsx_d3d12_backend.c.
 *
 * One run takes a scenario and a mode. Mode off leaves the switch of the
 * scenario unset. Mode on sets it to 1 before cpu_surface_init, which reads
 * it once. The run prints TRACE lines with the counts of the model and one
 * PASS line per property. cpu_surface_shutdown prints the
 * [RSX_FLIP_PIPELINE] line of each switch to stderr. */
#include <stddef.h>
#include "ps3emu/guest_read_sync.h"
#include "rsx_read_sync_memo.h"

/* FLIP_MODEL_HEAD */

/* The surface and the backend state that the unit reads. */
typedef struct {
  ID3D12Resource *res;
  u32 off, w, h, dxgi;
  int st;
  u32 cpu_address, cpu_pitch, cpu_format;
  u64 replay_writes, gpu_generation, cpu_generation;
  u64 gpu_fence;
  ID3D12Resource *cpu_readback;
} OffRT;
#define CPU_SURFACE_CAPACITY 4
/* The fields of the FIFO state that the unit reads. */
typedef struct {
  int color_target;
  u32 surface_color_dma[4], surface_color_offset[4],
      surface_color_pitch[4];
  int in_begin_end;
  u32 surface_format, surface_clip_x, surface_clip_y, surface_clip_w, surface_clip_h;
} rsx_state;
static struct {
  ID3D12Device *device;
  ID3D12CommandQueue *cmd_queue;
  OffRT off_rt[CPU_SURFACE_CAPACITY];
  u32 frame_index;
  ID3D12Fence *fence;
  const rsx_state *current_rsx_state;
  u32 draw_count;
  struct {
    struct {
      u32 offset;
      int initialized;
    } surfaces[1];
    u32 count;
  } depth_cache;
} s_d3d;
/* The record of one draw, as far as the unit reads it. */
typedef struct {
  u32 cpu_address[4], cpu_pitch[4];
  u32 rt_off, rt_mrt[3], rt_h;
  unsigned rt_fmt;
} D3D12DrawRecord;
#define CELL_GCM_CONTEXT_DMA_MEMORY_FRAME_BUFFER 0
#define CELL_GCM_CONTEXT_DMA_MEMORY_HOST_BUFFER 1
static u32 cellGcmResolveLocated(int local, u32 offset) {
  (void)local;
  return offset;
}

/* FLIP_MODEL_TAIL */

/* ---- The queue lock and the thread id of the renderer ---- */
static unsigned lock_exclusive, lock_shared;
static void AcquireSRWLockExclusive(SRWLOCK *l) {
  REQUIRE(!l->p, "a second holder of the queue lock");
  l->p = (void *)1;
  ++lock_exclusive;
}
static void ReleaseSRWLockExclusive(SRWLOCK *l) {
  REQUIRE(l->p == (void *)1, "release of a lock that is not held exclusive");
  l->p = NULL;
}
static void AcquireSRWLockShared(SRWLOCK *l) {
  REQUIRE(!l->p, "a second holder of the queue lock");
  l->p = (void *)2;
  ++lock_shared;
}
static void ReleaseSRWLockShared(SRWLOCK *l) {
  REQUIRE(l->p == (void *)2, "release of a lock that is not held shared");
  l->p = NULL;
}
static LONG InterlockedCompareExchange(volatile LONG *p, LONG exchange,
                                       LONG comparand) {
  return __sync_val_compare_and_swap(p, comparand, exchange);
}
static DWORD GetCurrentThreadId(void) { return 1; }
static int SetEvent(HANDLE h) {
  ((FakeEvent *)h)->armed = 1;
  return 1;
}
/* The client wakes the renderer with this event. No scenario calls it. */
static void *cellGcm_fifo_kick_event(void) {
  REQUIRE(0, "no client request reaches the kick event of this scenario");
  return NULL;
}
/* The snapshot fast path of the unit reads guest memory through these. */
static HANDLE GetCurrentProcess(void) { return (HANDLE)1; }
static int ReadProcessMemory(HANDLE process, const void *base, void *out,
                             SIZE_T bytes, SIZE_T *copied) {
  (void)process;
  memcpy(out, base, bytes);
  *copied = bytes;
  return 1;
}
/* One tick of the host clock is one microsecond in the report. */
static int QueryPerformanceFrequency(LARGE_INTEGER *f) {
  f->QuadPart = 1000000;
  return 1;
}

/* ---- The environment: the switch under test, else the model of the
 * prefetch fixture ---- */
#undef getenv
static const char *flip_switch_name, *flip_switch_value;
static const char *flip_getenv(const char *name) {
  return flip_switch_name && !strcmp(name, flip_switch_name)
             ? flip_switch_value
             : fixture_getenv(name);
}
#define getenv flip_getenv

/* The backend reads RSX_RETIRE_STATS through this header. */
#include "rsx_env_once.h"
#include "rsx_retire_stats.h"
#include "rsx_surface_samples.h"
/* The client side of the queue is not under test: init installs these names. */
static void cpu_surface_request(u32 address, u32 bytes, void *opaque) {
  (void)address;
  (void)bytes;
  (void)opaque;
  REQUIRE(0, "no read reaches the client request of this scenario");
}
static void cpu_surface_given_request(u32 address, u32 bytes, void *opaque) {
  (void)address;
  (void)bytes;
  (void)opaque;
  REQUIRE(0, "no allocator gives memory away in this scenario");
}
/* The names of the backend that end the targets of such a block. */
static void wait_for_gpu_required(void) {
  REQUIRE(0, "no scenario waits for the end of a target");
}
static void rt_cube_forget(u32 address, u64 end) {
  (void)address;
  (void)end;
  REQUIRE(0, "no cube of a target ends in this scenario");
}
static void off_rt_drop(int slot) {
  (void)slot;
  REQUIRE(0, "no target ends in this scenario");
}

/* The replay helper is off here: check_rsx_replay_thread.py has its rules. */
#define replay_join() ((void)0)
#define replay_in_flight() 0
/* PRODUCTION_REGION */

/* The snapshot path is not under test. */
static void cpu_surface_snapshot_trace(CpuSurfaceRequest *request) {
  (void)request;
  REQUIRE(0, "no snapshot request reaches this scenario");
}
static int cpu_surface_snapshot(const VmReadSnapshotRange *ranges, u32 count,
                                void *staging, u32 output_bytes) {
  (void)ranges;
  (void)count;
  (void)staging;
  (void)output_bytes;
  return VM_READ_SNAPSHOT_UNAVAILABLE;
}

/* PRODUCTION_REST */

/* The client side of the queue. A read waits in the queue until the renderer
 * serves it. enqueue returns the index of the read. */
static CpuSurfaceRequest s_requests[4];
static unsigned s_request_count;
static unsigned enqueue(u32 address, u32 bytes) {
  CpuSurfaceRequest *request = &s_requests[s_request_count];
  REQUIRE(s_request_count < 4, "at most four queued requests");
  memset(request, 0, sizeof *request);
  request->address = address;
  request->bytes = bytes;
  request->status = -1;
  request->done = CreateEventA(NULL, FALSE, FALSE, NULL);
  AcquireSRWLockExclusive(&s_cpu_surface_lock);
  if (s_cpu_surface_tail)
    s_cpu_surface_tail->next = request;
  else
    s_cpu_surface_head = request;
  s_cpu_surface_tail = request;
  ReleaseSRWLockExclusive(&s_cpu_surface_lock);
  return s_request_count++;
}
static int served(unsigned at) {
  return s_requests[at].status == 0 &&
         ((FakeEvent *)s_requests[at].done)->armed;
}

/* ---- Scenario helpers ---- */
static ID3D12Device s_device = {&s_dev_vtbl};
static ID3D12CommandQueue s_queue = {&s_queue_vtbl};
static void start(const char *name, const char *value) {
  static uint8_t memory[0x10000];
  vm_base = memory;
  s_d3d.device = &s_device;
  s_d3d.cmd_queue = &s_queue;
  flip_switch_name = name;
  flip_switch_value = value;
  cpu_surface_init();
}
/* The renderer binds a 4x2 surface (pitch 32, 8 bytes a pixel) at address. */
static OffRT *surface(int slot, u32 off, u32 address) {
  OffRT *r = &s_d3d.off_rt[slot];
  memset(r, 0, sizeof *r);
  r->res = calloc(1, sizeof *r->res);
  r->res->lpVtbl = &s_res_vtbl;
  r->res->surface = 1;
  r->res->w = 4;
  r->res->h = 2;
  r->res->host_bpp = 8;
  r->off = off;
  r->w = 4;
  r->h = 2;
  r->st = D3D12_RESOURCE_STATE_RENDER_TARGET;
  r->cpu_address = address;
  r->cpu_pitch = 32;
  r->cpu_format = 11;
  return r;
}
static void trace(const char *what) {
  printf("TRACE %s exclusive=%u shared=%u host_waits=%u submitted=%u copies=%u\n",
         what, lock_exclusive, lock_shared, host_waits, gpu_submitted,
         readbacks_created);
}

/* ---- RSX_HEAD_HINT ---- */
/* The two queue calls of rsx_d3d12_backend_pump_messages, in its order. */
static void pump(void) {
  (void)cpu_surface_snapshot_pending();
  cpu_surface_service(0);
}
static int run_head_hint(int on) {
  OffRT *r = surface(0, 0x2A30480, 0x1000);
  unsigned exclusive, shared;
  pump();
  REQUIRE(s_cpu_surface_thread != 0, "the first pump registers the renderer thread");
  pump();
  pump();
  exclusive = lock_exclusive;
  shared = lock_shared;
  trace("head_hint_empty");
  if (on)
    REQUIRE(exclusive == 0 && shared == 0,
            "RSX_HEAD_HINT=1 takes no lock for an empty queue");
  else
    REQUIRE(exclusive == 3 && shared == 3,
            "with the switch off each pump takes both locks");
  puts("PASS: the owner is registered and the empty pumps are counted");
  enqueue(r->cpu_address, 8);
  pump();
  REQUIRE(served(0), "the queued read is served");
  if (on)
    REQUIRE(lock_exclusive == exclusive + 2 && lock_shared == shared + 1,
            "RSX_HEAD_HINT=1 takes both locks for a queued request, after the enqueue");
  trace("head_hint_served");
  puts("PASS: a queued request is served with the switch on and with it off");
  return 0;
}
/* ---- RSX_SERVICE_AT_BOUNDARY ---- */
/* One recorded draw. Its colour target is surface 0. */
static void draw_surface0(void) {
  D3D12DrawRecord draw;
  rsx_state state;
  memset(&draw, 0, sizeof draw);
  memset(&state, 0, sizeof state);
  state.surface_color_dma[0] = CELL_GCM_CONTEXT_DMA_MEMORY_FRAME_BUFFER;
  state.surface_color_offset[0] = 0x2A30480;
  state.surface_color_pitch[0] = 32;
  draw.rt_off = 0x2A30480;
  draw.rt_h = 2;
  s_d3d.current_rsx_state = &state;
  cpu_surface_capture(&draw);
  s_d3d.current_rsx_state = NULL;
}
static int run_service_boundary(int on) {
  /* The read touches surface 1. The draw writes surface 0. They are disjoint. */
  OffRT *read = surface(1, 0x1A80500, 0x1000);
  unsigned first, second;
  cpu_surface_service(0); /* registers the owner thread, as the first pump does */
  first = enqueue(read->cpu_address, 8);
  draw_surface0();
  if (on)
    REQUIRE(!served(first),
            "RSX_SERVICE_AT_BOUNDARY=1: a recorded draw does not serve the queue");
  else
    REQUIRE(served(first),
            "with the switch off a recorded draw serves a disjoint read");
  printf("TRACE service_boundary draw served=%d\n", (int)served(first));
  puts("PASS: the draw boundary behaves as the switch says");
  second = enqueue(read->cpu_address + 8, 8);
  (void)cpu_surface_drain_boundary(NULL);
  if (on)
    REQUIRE(served(first) && served(second),
            "RSX_SERVICE_AT_BOUNDARY=1: the drain boundary serves both reads");
  else
    REQUIRE(served(first) && !served(second),
            "with the switch off the drain boundary serves nothing");
  puts("PASS: the drain boundary behaves as the switch says");
  cpu_surface_batch_closed();cpu_surface_batch_submitted();
  cpu_surface_service(0); /* the pump boundary */
  REQUIRE(served(first) && served(second),
          "the pump boundary serves the queue");
  trace("service_boundary");
  return 0;
}
/* ---- RSX_COPY_INTO_WRITER_BATCH ---- */
/* One batch whose replay writes surface 0. The renderer appends the copy
 * before Close and completes it after ExecuteCommandLists, as render_frame
 * does. The list is the command list of the unit. */
static void batch_writes_surface0(void) {
  const int none[3] = {-1, -1, -1};
  ID3D12CommandList *lists[] = {(ID3D12CommandList *)s_cpu_surface_list};
  REQUIRE(s_cpu_surface_alloc->lpVtbl->Reset(s_cpu_surface_alloc) >= 0 &&
              s_cpu_surface_list->lpVtbl->Reset(
                  s_cpu_surface_list, s_cpu_surface_alloc, NULL) >= 0,
          "the command list of the unit resets");
  s_cpu_surface_recording = 1;
  cpu_surface_written(0, none);
  s_cpu_surface_recording = 0;
  cpu_surface_prefetch_append(s_cpu_surface_list);
  REQUIRE(s_cpu_surface_list->lpVtbl->Close(s_cpu_surface_list) >= 0,
          "the command list of the unit closes");
  s_d3d.cmd_queue->lpVtbl->ExecuteCommandLists(s_d3d.cmd_queue, 1, lists);
  cpu_surface_prefetch_appended();
}
/* The list of the unit counts its copies. s_cpu_surface_fence_value counts
 * the fence waits of the unit: a read on the old path records one copy and
 * waits twice. */
static int run_writer_batch(int on) {
  /* Surface 0 is the only listed surface. */
  OffRT *r = surface(0, 0x2A30480, 0x1000);
  unsigned unbinds = s_list_unbinds;
  unsigned copies = s_cpu_surface_list->copies;
  u64 waits = s_cpu_surface_fence_value;
  fixture_prefetch_env = "02A30480";
  start("RSX_COPY_INTO_WRITER_BATCH", on ? "1" : NULL);
  cpu_surface_service(0); /* registers the owner thread, as the first pump does */
  batch_writes_surface0();
  printf("TRACE writer_batch batch unbinds=%u copies=%u\n",
         s_list_unbinds - unbinds, s_cpu_surface_list->copies - copies);
  if (on)
    REQUIRE(s_list_unbinds == unbinds + 1 &&
                s_cpu_surface_list->copies == copies + 1,
            "RSX_COPY_INTO_WRITER_BATCH=1: the batch holds one copy and the unbind");
  else
    REQUIRE(s_list_unbinds == unbinds && s_cpu_surface_list->copies == copies,
            "with the switch off the batch records nothing more");
  puts(on ? "PASS: the batch holds the copy and the unbind"
          : "PASS: with the switch off the batch records nothing more");
  cpu_surface_copy(r);
  printf("TRACE writer_batch read copies=%u waits=%llu\n",
         s_cpu_surface_list->copies - copies,
         (unsigned long long)(s_cpu_surface_fence_value - waits));
  if (on)
    REQUIRE(s_cpu_surface_list->copies == copies + 1 &&
                s_cpu_surface_fence_value == waits &&
                r->cpu_generation == r->gpu_generation,
            "RSX_COPY_INTO_WRITER_BATCH=1: the read packs the copy of the batch and records nothing");
  else
    REQUIRE(s_cpu_surface_list->copies == copies + 1 &&
                s_cpu_surface_fence_value == waits + 2 &&
                r->cpu_generation == r->gpu_generation,
            "with the switch off the read records its own copy");
  puts(on ? "PASS: the read packs the copy of the batch and records nothing"
          : "PASS: with the switch off the read records its own copy");
  /* A later batch wrote the surface and left the entry alone, as it does
   * while the GPU still writes the readback of the entry. */
  r->gpu_generation++;
  cpu_surface_copy(r);
  printf("TRACE writer_batch left_alone copies=%u waits=%llu\n",
         s_cpu_surface_list->copies - copies,
         (unsigned long long)(s_cpu_surface_fence_value - waits));
  if (on)
    REQUIRE(s_cpu_surface_list->copies == copies + 2 &&
                s_cpu_surface_fence_value == waits + 2,
            "RSX_COPY_INTO_WRITER_BATCH=1: a read without a copy takes the old path");
  else
    REQUIRE(s_cpu_surface_list->copies == copies + 2 &&
                s_cpu_surface_fence_value == waits + 4,
            "with the switch off the second read takes the old path");
  puts(on ? "PASS: a read without a copy takes the old path"
          : "PASS: with the switch off the second read takes the old path");
  trace("writer_batch");
  return 0;
}

/* The backend functions that submit_record_capacity calls. */
static int s_present_this_frame = 1;
static unsigned model_retires, model_renders;
static int s_model_overlap;
static void record_batch_retire(void) { ++model_retires; }
/* gpu_pso_retire at the start of the real render_frame waits for the GPU in
 * every batch. The model counts that wait. */
static unsigned model_frame_waits;
static void render_frame(void) { ++model_frame_waits; ++model_renders; }
static int drain_overlap(void) { return s_model_overlap; }

/* PRODUCTION_CAPACITY */
/* ---- RSX_FENCE_NONBLOCK ---- */
/* One batch writes surface 0 and ends. move_to_next_frame signals the frame
 * fence of the backend with the value of the batch and reports the value to
 * the unit. */
static void batch_writes_and_signals(u64 value) {
  const int none[3] = {-1, -1, -1};
  cpu_surface_written(0, none);
  s_d3d.cmd_queue->lpVtbl->Signal(s_d3d.cmd_queue, s_d3d.fence, value);
  rsx_flip_batch_signalled(s_d3d.fence, value);
}
static int run_fence_nonblock(int on) {
  OffRT *r = surface(0, 0x2A30480, 0x1000);
  u64 waits;
  /* No listed surface: the read takes the old copy path. */
  fixture_prefetch_env = NULL;
  start("RSX_FENCE_NONBLOCK", on ? "1" : NULL);
  /* The frame fence of the backend. The backend creates it in the same way. */
  REQUIRE(s_d3d.device->lpVtbl->CreateFence(s_d3d.device, 0, 0,
                                            &IID_ID3D12Fence,
                                            (void **)&s_d3d.fence) >= 0,
          "the frame fence of the backend exists");
  cpu_surface_service(0); /* registers the owner thread, as the first pump does */
  /* 1. The GPU finished the batch that wrote the surface. */
  batch_writes_and_signals(7);
  gpu_run();
  waits = s_cpu_surface_fence_value;
  cpu_surface_copy(r);
  printf("TRACE fence_nonblock finished waits=%llu\n",
         (unsigned long long)(s_cpu_surface_fence_value - waits));
  if (on)
    REQUIRE(s_cpu_surface_fence_value == waits + 1 &&
                r->cpu_generation == r->gpu_generation,
            "RSX_FENCE_NONBLOCK=1: a finished writer batch needs only the wait of the copy");
  else
    REQUIRE(s_cpu_surface_fence_value == waits + 2 &&
                r->cpu_generation == r->gpu_generation,
            "with the switch off the read waits twice");
  puts(on ? "PASS: a finished writer batch needs only the wait of the copy"
          : "PASS: with the switch off the read waits twice");
  /* 2. The GPU still runs the batch that wrote the surface. The read takes
   * the first wait. */
  r->gpu_generation++;
  batch_writes_and_signals(9);
  waits = s_cpu_surface_fence_value;
  cpu_surface_copy(r);
  printf("TRACE fence_nonblock running waits=%llu\n",
         (unsigned long long)(s_cpu_surface_fence_value - waits));
  REQUIRE(s_cpu_surface_fence_value == waits + 2 &&
              r->cpu_generation == r->gpu_generation,
          "a writer batch in flight takes the first wait");
  puts("PASS: a writer batch in flight takes the first wait");
  trace("fence_nonblock");
  return 0;
}
/* ---- RSX_NO_BATCH_RETIRE ---- */
static int run_no_batch_retire(int on) {
  start("RSX_NO_BATCH_RETIRE", on ? "1" : NULL);
  /* RSX_DRAIN_OVERLAP=1: the trailing retire is off. */
  s_model_overlap = 1;
  submit_record_capacity(NULL, 0);
  printf("TRACE no_batch_retire overlap retires=%u frame_waits=%u renders=%u\n",
         model_retires, model_frame_waits, model_renders);
  if (on)
    REQUIRE(model_retires == 0 && model_frame_waits == 1 && model_renders == 1,
            "RSX_NO_BATCH_RETIRE=1: with overlap on only the wait in render_frame retires the batch");
  else
    REQUIRE(model_retires == 1 && model_frame_waits == 1 && model_renders == 1,
            "with the switch off the leading retire runs");
  puts(on ? "PASS: with overlap on only render_frame waits for the GPU"
          : "PASS: with the switch off the leading retire runs");
  /* Without overlap both retires stay. */
  s_model_overlap = 0;
  submit_record_capacity(NULL, 0);
  printf("TRACE no_batch_retire serial retires=%u frame_waits=%u renders=%u\n",
         model_retires, model_frame_waits, model_renders);
  REQUIRE(model_retires == (on ? 2u : 3u) && model_frame_waits == 2 &&
              model_renders == 2,
          "without overlap both retires run");
  puts("PASS: without overlap both retires run");
  trace("no_batch_retire");
  return 0;
}

int main(int argc, char **argv) {
#ifdef _WIN32
  _set_abort_behavior(0, _WRITE_ABORT_MSG | _CALL_REPORTFAULT);
#endif
  int on, result;
  if (argc != 3 || (strcmp(argv[2], "off") && strcmp(argv[2], "on"))) {
    fprintf(stderr, "usage: check <scenario> <off|on>\n");
    return 2;
  }
  on = !strcmp(argv[2], "on");
  if (!strcmp(argv[1], "head-hint")) {
    start("RSX_HEAD_HINT", on ? "1" : NULL);
    result = run_head_hint(on);
  } else if (!strcmp(argv[1], "service-boundary")) {
    start("RSX_SERVICE_AT_BOUNDARY", on ? "1" : NULL);
    result = run_service_boundary(on);
  } else if (!strcmp(argv[1], "writer-batch")) {
    start("RSX_COPY_INTO_WRITER_BATCH", on ? "1" : NULL);
    result = run_writer_batch(on);
  } else if (!strcmp(argv[1], "no-batch-retire")) {
    start("RSX_NO_BATCH_RETIRE", on ? "1" : NULL);
    result = run_no_batch_retire(on);
  } else if (!strcmp(argv[1], "fence-nonblock")) {
    start("RSX_FENCE_NONBLOCK", on ? "1" : NULL);
    result = run_fence_nonblock(on);
  } else {
    fprintf(stderr, "FAIL: unknown scenario %s\n", argv[1]);
    return 2;
  }
  cpu_surface_shutdown();
  return result;
}
