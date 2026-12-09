/* Switches of the RSX flip pipeline against an authored GPU and queue model.
 *
 * The checker inserts at its marks:
 *   FLIP_MODEL_HEAD, FLIP_MODEL_TAIL  the D3D12 and Win32 model of
 *     scripts/fixtures/cpu_surface_prefetch.c, cut around its OffRT and
 *     s_d3d. This file defines both again, with the fields of the backend
 *     sites that the switches change.
 *   PRODUCTION_REGION   rsx_cpu_surface.inc, from CpuSurfaceRequest to
 *     cpu_surface_snapshot_trace.
 *   PRODUCTION_REST     rsx_cpu_surface.inc, from cpu_surface_service to the
 *     end of the file, without the client request function. The client side
 *     of the queue is not under test; the scenario queues a request itself.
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
  u64 gpu_generation, cpu_generation;
  ID3D12Resource *cpu_readback;
} OffRT;
#define CPU_SURFACE_CAPACITY 4
/* The fields of the FIFO state that the unit reads. */
typedef struct {
  int color_target;
  u32 surface_color_dma[4], surface_color_offset[4],
      surface_color_pitch[4];
  int in_begin_end;
} rsx_state;
static struct {
  ID3D12Device *device;
  ID3D12CommandQueue *cmd_queue;
  OffRT off_rt[CPU_SURFACE_CAPACITY];
  u32 frame_index;
  const rsx_state *current_rsx_state;
  u32 draw_count;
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
/* The client side of the queue is not under test: init installs this name. */
static void cpu_surface_request(u32 address, u32 bytes, void *opaque) {
  (void)address;
  (void)bytes;
  (void)opaque;
  REQUIRE(0, "no read reaches the client request of this scenario");
}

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
static rsx_read_sync_memo s_cpu_surface_mark_memo;

/* PRODUCTION_REST */

/* The client side of the queue. One read waits in the queue until the
 * renderer serves it. */
static CpuSurfaceRequest s_request;
static void enqueue(u32 address, u32 bytes) {
  memset(&s_request, 0, sizeof s_request);
  s_request.address = address;
  s_request.bytes = bytes;
  s_request.status = -1;
  s_request.done = CreateEventA(NULL, FALSE, FALSE, NULL);
  AcquireSRWLockExclusive(&s_cpu_surface_lock);
  if (s_cpu_surface_tail)
    s_cpu_surface_tail->next = &s_request;
  else
    s_cpu_surface_head = &s_request;
  s_cpu_surface_tail = &s_request;
  ReleaseSRWLockExclusive(&s_cpu_surface_lock);
}
static int served(void) {
  return s_request.status == 0 && ((FakeEvent *)s_request.done)->armed;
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
  REQUIRE(served(), "the queued read is served");
  if (on)
    REQUIRE(lock_exclusive == exclusive + 2 && lock_shared == shared + 1,
            "RSX_HEAD_HINT=1 takes both locks for a queued request, after the enqueue");
  trace("head_hint_served");
  puts("PASS: a queued request is served with the switch on and with it off");
  return 0;
}

/* The backend functions that submit_record_capacity calls. */
static int s_present_this_frame = 1;
static unsigned model_retires, model_renders;
static int s_model_overlap;
static void record_batch_retire(void) { ++model_retires; }
static void render_frame(void) { ++model_renders; }
static int drain_overlap(void) { return s_model_overlap; }

/* PRODUCTION_CAPACITY */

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
  } else {
    fprintf(stderr, "FAIL: unknown scenario %s\n", argv[1]);
    return 2;
  }
  cpu_surface_shutdown();
  return result;
}
