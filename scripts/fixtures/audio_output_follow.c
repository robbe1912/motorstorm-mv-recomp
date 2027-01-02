/* cellAudio.c with sound devices made of memory (or, with --devices, the real
 * ones of this PC): the output has to follow the default device of Windows.
 * Each block that is mixed carries its number, so a lost, doubled or late
 * block shows. Built and run by scripts/check_audio_output_follow.py. */
#define CINTERFACE
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <timeapi.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <audiopolicy.h>
#include <propsys.h>
#include <process.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef HRESULT (WINAPI *CreateInstanceFn)(REFCLSID, IUnknown*, DWORD, REFIID, void**);
static HRESULT WINAPI make_devices(REFCLSID cls, IUnknown* outer, DWORD where, REFIID iid, void** out);
static HANDLE make_event(LPSECURITY_ATTRIBUTES security, BOOL manual, BOOL initial, LPCWSTR name);
typedef unsigned (__stdcall *ThreadEntry)(void*);
static uintptr_t start_thread(void*, unsigned, ThreadEntry, void*, unsigned, unsigned*);
static HRESULT init_com(void*, DWORD);
static void end_com(void);
static DWORD wait_for(HANDLE, DWORD);
static BOOL signal_event(HANDLE);
static BOOL close_handle(HANDLE);
#define CoCreateInstance make_devices
#define CreateEventW make_event
#define _beginthreadex start_thread
#define CoInitializeEx init_com
#define CoUninitialize end_com
#define WaitForSingleObject wait_for
#define SetEvent signal_event
#define CloseHandle close_handle
#include "cellAudio.c"
#undef CloseHandle
#undef SetEvent
#undef WaitForSingleObject
#undef CoUninitialize
#undef CoInitializeEx
#undef _beginthreadex
#undef CreateEventW
#undef CoCreateInstance

#define EXPECT(what) do { if (!(what)) { printf("FAIL line %d: %s\n", __LINE__, #what); fflush(stdout); ExitProcess(1); } } while (0)

static double now_ms(void)
{
    static LARGE_INTEGER f;
    LARGE_INTEGER c;
    if (!f.QuadPart) QueryPerformanceFrequency(&f);
    QueryPerformanceCounter(&c);
    return c.QuadPart * 1000.0 / f.QuadPart;
}
#define UNTIL(what, ms) do { const double t_ = now_ms() + (ms); while (!(what) && now_ms() < t_) Sleep(1); EXPECT(what); } while (0)

/* ---- The guest's side: one stereo port, refilled at each block event. ---- */

/* What the guest memory's functions need. The test never calls them; the read
 * sync comes from runtime/memory/guest_read_sync.c. */
uint8_t*     vm_base;
uint32_t     ppu_vm_size;
int          g_resv_store_active;
uint32_t     g_ww_lo, g_ww_hi;
volatile int g_spu_coh_armed;
void ppu_resv_break_store(uint64_t ea) { (void)ea; }
void ps3_ww_report_inline(uint32_t a, uint64_t v, int w) { (void)a; (void)v; (void)w; }
int  spu_coh_is_reserved(uint32_t a) { (void)a; return 0; }
void spu_coh_notify_write(uint32_t a) { (void)a; }
void spu_lockline_lock(void) {}
void spu_lockline_unlock(void) {}
uint32_t sysmem_spu_alias_fixup(uint32_t ea) { return ea; }
int sysmem_alias_own(uint32_t addr, uint32_t size) { return addr == 0x58000000u && size == 0x200000u; }
void ps3_thread_setname(uintptr_t thread, const char* name) { (void)thread; (void)name; }
uint32_t sys_event_queue_create_direct(uint64_t key, int32_t size) { (void)key; (void)size; return 0; }

static float         g_ring[CELL_AUDIO_BLOCK_8 * CELL_AUDIO_BLOCK_SAMPLES * 2];
static volatile LONG g_events;            /* block events so far */
static double        g_last_event, g_longest_gap;
static double        g_probe_refused_at;  /* first refusal to the next guest event */
static int           g_silent;            /* --devices: play nothing */

static float block_tag(LONG n) { return (float)(n % 8192 + 1) / 16384.0f; }

static void put_block(LONG n)
{
    const float v = g_silent ? 0.0f : block_tag(n);
    uint32_t    w;
    memcpy(&w, &v, 4);
    w = _byteswap_ulong(w);
    float* at = g_ring + (n % CELL_AUDIO_BLOCK_8) * CELL_AUDIO_BLOCK_SAMPLES * 2;
    for (int i = 0; i < CELL_AUDIO_BLOCK_SAMPLES * 2; i++) memcpy(at + i, &w, 4);
}

uint32_t sys_event_find_queue_by_key(uint64_t key) { (void)key; return 1; }
int sys_event_queue_push_by_id(uint32_t id, uint64_t s, uint64_t a, uint64_t b, uint64_t c)
{
    (void)id; (void)s; (void)a; (void)b; (void)c;
    /* The queue can become visible just after a mix that did not read the port. */
    if (!s_ports[0].read_index) return 0;
    const double t = now_ms();
    if (g_probe_refused_at) {
        EXPECT(t - g_probe_refused_at < 50);
        g_probe_refused_at = 0;
    }
    if (g_last_event && t - g_last_event > g_longest_gap) g_longest_gap = t - g_last_event;
    g_last_event = t;
    put_block(g_events + CELL_AUDIO_BLOCK_8);     /* the block just played is free again */
    InterlockedIncrement(&g_events);
    return 0;
}

static void start_guest(void)
{
    EXPECT(cellAudioInit() == CELL_OK);
    mutex_lock(&s_audio_mutex);
    const LONG next = g_events;
    for (LONG n = next; n < next + CELL_AUDIO_BLOCK_8; n++) put_block(n);
    s_ports[0].param.nChannel = 2;
    s_ports[0].param.nBlock = CELL_AUDIO_BLOCK_8;
    s_ports[0].param.level = 1.0f;
    s_ports[0].buffer = g_ring;
    s_ports[0].read_index = next;
    s_ports[0].in_use = s_ports[0].running = 1;
    s_notify_queues[0].key = 1;
    s_notify_queues[0].in_use = 1;
    mutex_unlock(&s_audio_mutex);
}

/* ---- Devices made of memory. ---- */

enum { DEVICES = 4, FRAMES = 1056, TAGS = (FRAMES + CELL_AUDIO_BLOCK_SAMPLES - 1) / CELL_AUDIO_BLOCK_SAMPLES };
typedef struct Stream Stream;
typedef struct {
    IMMDevice     com;                     /* first: a Device* is its IMMDevice* */
    const WCHAR*  name;
    volatile LONG streams, opened, blocks; /* open now, ever opened, blocks written */
    volatile LONG tagged;                  /* full blocks checked in a fault case */
    LONG played, first_played, last_played, gaps; /* complete tags consumed by the device clock */
    volatile LONG generation;              /* a stream of an older one is invalid */
    volatile LONG broken;                  /* cannot be opened */
    volatile LONG away;                    /* its plug is out: known, but not active */
    int           needs_convert, no_events;
    DWORD         slow_ms;                 /* time that Initialize takes */
    double        speed;                   /* of its clock, 1 = ours */
} Device;
struct Stream {
    IAudioClient       client;
    IAudioRenderClient render;
    ISimpleAudioVolume volume;
    Device*            device;
    int                initialized, muted, invalid;
    LONG               refs, generation, running;
    UINT64             written;
    double             since;
    LONG               tags[TAGS];
    unsigned           head, pending;
    UINT32             held;               /* stop the clock with a known tail */
    int                full, full_checks, refusing;
    LONG               full_at;            /* guest events when the queue stopped */
    HANDLE             event;
    float              buffer[FRAMES * 2];
};
static Device g_dev[DEVICES];
static Device* volatile g_default;                       /* NULL: Windows has no device */
static IMMNotificationClient* volatile g_client;
static volatile LONG g_lookups, g_enumerators, g_last_block = -1, g_lost, g_writer;
static const char* volatile g_failure;
static volatile LONG g_rejected;
static int g_check_blocks;
static int g_mute;
static volatile LONG g_handles, g_workers, g_signals;
static volatile LONG g_waits, g_tail_probes;
static volatile LONG g_miss_return;
static _Thread_local int g_mixer, g_com, g_notifying;
static HANDLE g_gate;

static int reject(const char* operation)
{
    const char* failure = g_failure;
    if (!failure || strcmp(failure, operation)) return 0;
    printf("INJECT %s\n", operation);
    InterlockedIncrement(&g_rejected);
    return 1;
}

/* Hold the call until the test publishes a replacement or Quit returns. */
static int hold(const char* operation)
{
    if (!reject(operation)) return 0;
    EXPECT(WaitForSingleObject(g_gate, 8000) == WAIT_OBJECT_0);
    return 1;
}

static unsigned __stdcall run_thread(void* arg)
{
    ThreadEntry entry = (ThreadEntry)arg;
    g_mixer = entry == audio_mix_thread_func;
    unsigned result = entry(NULL);
    EXPECT(!g_com);
    return result;
}

static uintptr_t start_thread(void* security, unsigned stack, ThreadEntry entry, void* arg,
                              unsigned flags, unsigned* id)
{
    EXPECT(!arg);
    if (entry == audio_device_thread_func) InterlockedIncrement(&g_workers);
    if (reject(entry == audio_mix_thread_func ? "MixerThread" : "DeviceThread")) return 0;
    uintptr_t h = _beginthreadex(security, stack, run_thread, (void*)entry, flags, id);
    if (h) InterlockedIncrement(&g_handles);
    return h;
}

static HRESULT init_com(void* reserved, DWORD mode)
{
    EXPECT(!g_com && mode == COINIT_MULTITHREADED);
    if (reject(g_mixer ? "MixerCOM" : "DeviceCOM")) return RPC_E_CHANGED_MODE;
    HRESULT hr = CoInitializeEx(reserved, mode);
    EXPECT(SUCCEEDED(hr));
    g_com = 1;
    return reject("AlreadyCOM") ? S_FALSE : hr;
}

static void end_com(void)
{
    EXPECT(g_com);
    g_com = 0;
    CoUninitialize();
}

static DWORD wait_for(HANDLE h, DWORD ms)
{
    const char* operation = h == s_device_wake ? "DeviceWait" :
                            h == s_mix_thread ? "MixerJoin" :
                            h == s_device_thread ? "DeviceJoin" : "OutputWait";
    if (!g_rejected && reject(operation)) {
        SetLastError(ERROR_INVALID_HANDLE);
        return WAIT_FAILED;
    }
    if (h == s_device_wake && ms) InterlockedIncrement(&g_waits);
    return WaitForSingleObject(h, ms);
}

static BOOL signal_event(HANDLE h)
{
    if (g_notifying) {
        InterlockedIncrement(&g_signals);
        hold("CallbackQuit");
        if (reject("CallbackSignal")) {
            SetLastError(ERROR_INVALID_HANDLE);
            return FALSE;
        }
    } else if (h == s_device_wake && ((g_mixer && InterlockedExchange(&g_miss_return, 0)) ||
                                      reject(g_mixer ? "ReturnSignal" : "ShutdownSignal"))) {
        SetLastError(ERROR_INVALID_HANDLE);
        return FALSE;
    }
    return SetEvent(h);
}

static BOOL close_handle(HANDLE h)
{
    EXPECT(CloseHandle(h));
    InterlockedDecrement(&g_handles);
    return TRUE;
}

static HANDLE make_event(LPSECURITY_ATTRIBUTES security, BOOL manual, BOOL initial, LPCWSTR name)
{
    if (!s_device_wake && reject("DeviceWake")) {
        SetLastError(ERROR_NOT_ENOUGH_MEMORY);
        return NULL;
    }
    /* Arm this fault only after the worker and device A have their events. */
    if (reject("CreateEventW")) {
        EXPECT(s_device_wake && g_dev[1].streams == 1);
        SetLastError(ERROR_NOT_ENOUGH_MEMORY);
        return NULL;
    }
    HANDLE h = CreateEventW(security, manual, initial, name);
    if (h) InterlockedIncrement(&g_handles);
    return h;
}

#define STREAM_OF_RENDER(r) ((Stream*)((char*)(r) - offsetof(Stream, render)))

/* ReleaseBuffer queues tags. Credit one only after the clock consumes its
 * last frame. A partial block still occupies one slot at the queue head. */
static UINT32 padding_of(Stream* s)
{
    if (s->held) return s->held;
    const double played = s->running ? (now_ms() - s->since) * 48.0 * s->device->speed : 0;
    const UINT32 left = played >= (double)s->written ? 0 : (UINT32)(s->written - (UINT64)played);
    const unsigned queued = (left + CELL_AUDIO_BLOCK_SAMPLES - 1) / CELL_AUDIO_BLOCK_SAMPLES;
    while (s->pending > queued) {
        const LONG tag = s->tags[s->head];
        s->head = (s->head + 1) % TAGS;
        s->pending--;
        if (tag < 0) continue;  /* silence before the guest starts */
        Device* d = s->device;
        if (!d->played) d->first_played = tag;
        else if (tag != (d->last_played + 1) % 8192) d->gaps++;
        d->last_played = tag;
        d->played++;
    }
    return left;
}
static int gone(Stream* s) { return s->generation != s->device->generation; }

static ULONG STDMETHODCALLTYPE client_ref(IAudioClient* c) { return InterlockedIncrement(&((Stream*)c)->refs); }
static ULONG stream_release(Stream* s)
{
    const LONG left = InterlockedDecrement(&s->refs);
    if (!left) { InterlockedDecrement(&s->device->streams); free(s); }
    return left;
}
static ULONG STDMETHODCALLTYPE client_release(IAudioClient* c) { return stream_release((Stream*)c); }
static HRESULT STDMETHODCALLTYPE client_init(IAudioClient* c, AUDCLNT_SHAREMODE mode, DWORD flags, REFERENCE_TIME length,
                                             REFERENCE_TIME period, const WAVEFORMATEX* f, LPCGUID session)
{
    (void)session;
    Stream* s = (Stream*)c;
    Device* d = s->device;
    EXPECT(!s->initialized);
    s->initialized = 1;
    EXPECT(mode == AUDCLNT_SHAREMODE_SHARED && period == 0);
    EXPECT((flags & AUDCLNT_STREAMFLAGS_EVENTCALLBACK) ? length == 0 : length > 0);
    EXPECT(!!(flags & AUDCLNT_STREAMFLAGS_NOPERSIST) == g_mute);
    if (d == &g_dev[1]) hold("DeviceTimeout");
    if ((flags & AUDCLNT_STREAMFLAGS_EVENTCALLBACK) && reject("Polling"))
        return AUDCLNT_E_EVENTHANDLE_NOT_EXPECTED;
    if (d->opened == 3 && g_failure && !strcmp(g_failure, "RetryStart")) {
        /* Queue a wake before Start fails and the worker removes the listener. */
        EXPECT(g_client && g_rejected == 2);
        g_notifying = 1;
        EXPECT(g_client->lpVtbl->OnDefaultDeviceChanged(g_client, eRender, eConsole, d->name) == S_OK);
        g_notifying = 0;
        EXPECT(g_signals == 1);
    }
    if (d->slow_ms) Sleep(d->slow_ms);
    if (d->needs_convert && !(flags & AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM)) return AUDCLNT_E_UNSUPPORTED_FORMAT;
    if (d->no_events && (flags & AUDCLNT_STREAMFLAGS_EVENTCALLBACK)) return AUDCLNT_E_EVENTHANDLE_NOT_EXPECTED;
    return f->nSamplesPerSec == 48000 && f->nChannels == 2 && f->wBitsPerSample == 32 ? S_OK : AUDCLNT_E_UNSUPPORTED_FORMAT;
}
static HRESULT STDMETHODCALLTYPE client_size(IAudioClient* c, UINT32* n)
{
    (void)c;
    /* Even a plausible size is not valid if the call failed. */
    *n = reject("short-buffer") ? CELL_AUDIO_BLOCK_SAMPLES - 1 : FRAMES;
    return reject("GetBufferSize") ? E_FAIL : S_OK;
}
static HRESULT STDMETHODCALLTYPE client_padding(IAudioClient* c, UINT32* n)
{
    Stream* s = (Stream*)c;
    EXPECT(g_com);
    EXPECT(!s->invalid);
    if (!g_rejected && (reject("GetCurrentPadding") || hold("ReadyPadding"))) {
        s->invalid = 1;
        return AUDCLNT_E_DEVICE_INVALIDATED;
    }
    /* Invalidate between blocks. Only the reopened stream will refuse GetBuffer. */
    if (g_mixer && !s->generation && g_failure && !strcmp(g_failure, "ProbeBuffer"))
        InterlockedIncrement(&s->device->generation);
    if (gone(s)) return AUDCLNT_E_DEVICE_INVALIDATED;
    /* Fail the first query or stop a full queue. RetryStart needs two
     * failed streams before the next open can test an expired deadline. */
    if (g_mixer && s->device == &g_dev[0] && !s->full &&
        (reject("RepeatPadding") || reject("RetryQuit") || (g_rejected < 2 && reject("RetryStart")) ||
         (s->written + CELL_AUDIO_BLOCK_SAMPLES > FRAMES && reject("RepeatFull")))) {
        static double previous;
        const double now = now_ms();
        if (g_rejected >= 3) EXPECT(now - previous >= 800);
        previous = now;
        if (!s->written) {
            s->invalid = 1;
            return AUDCLNT_E_DEVICE_INVALIDATED;
        }
        s->full_at = g_events;
        s->full = 1;
    }
    if (!g_rejected && reject("PaddingStuck")) s->full = 1;
    if (s->full) {
        EXPECT(++s->full_checks < 4096);
        *n = FRAMES;
        EXPECT(SetEvent(s->event));  /* spurious wake, still no room */
        return S_OK;
    }
    *n = padding_of(s);
    if (!g_mixer && s->held) {
        EXPECT(++g_tail_probes < 4096);
        if (!strcmp(g_failure, "Tail")) {
            /* Resume only when the worker sees the queued frames. */
            s->written = s->held;
            s->since = now_ms();
            s->held = 0;
        }
    }
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE client_start(IAudioClient* c)
{
    Stream* s = (Stream*)c;
    EXPECT(!g_mute || s->muted);
    if (reject("Start")) return E_FAIL;
    if (g_failure && !strcmp(g_failure, "RetryStart")) {
        static ULONGLONG retry_after;
        const ULONGLONG now = GetTickCount64();
        EXPECT(now >= retry_after);
        if (s->device->opened >= 2) retry_after = now + 1000;
        if (s->device->opened == 3 && reject("RetryStart")) return E_FAIL;
    }
    ((Stream*)c)->since = now_ms();
    ((Stream*)c)->running = 1;
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE client_stop(IAudioClient* c)
{
    Stream* s = (Stream*)c;
    EXPECT(g_com && !g_mixer);
    if (s->full && g_rejected >= 2) EXPECT(g_events >= s->full_at + 25);
    if (s->refusing && g_failure && !strcmp(g_failure, "BufferStuck")) EXPECT(s->refusing == 16);
    if (s->held && !strcmp(g_failure, "StalledTail"))
        EXPECT(g_dev[1].blocks >= 5);  /* the mixer keeps feeding B during the wait */
    padding_of(s);  /* Stop discards what is still in the queue. */
    s->running = 0;
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE client_event(IAudioClient* c, HANDLE e)
{
    if (reject("SetEventHandle")) return E_FAIL;
    ((Stream*)c)->event = e;
    return S_OK;
}
#define STREAM_OF_VOLUME(v) ((Stream*)((char*)(v) - offsetof(Stream, volume)))
static ULONG STDMETHODCALLTYPE volume_release(ISimpleAudioVolume* v) { return stream_release(STREAM_OF_VOLUME(v)); }
static HRESULT STDMETHODCALLTYPE volume_mute(ISimpleAudioVolume* v, BOOL mute, LPCGUID context)
{
    (void)context;
    EXPECT(mute && g_mute);
    if (reject("SetMute")) return E_FAIL;
    STREAM_OF_VOLUME(v)->muted = 1;
    return S_OK;
}
static ISimpleAudioVolumeVtbl g_volume_vtbl = { .Release = volume_release, .SetMute = volume_mute };

static HRESULT STDMETHODCALLTYPE client_service(IAudioClient* c, REFIID iid, void** out)
{
    if (IsEqualIID(iid, &ps3r_IID_ISimpleAudioVolume)) {
        if (reject("VolumeService")) return E_NOINTERFACE;
        client_ref(c);
        *out = &((Stream*)c)->volume;
        return S_OK;
    }
    if (!IsEqualIID(iid, &ps3r_IID_IAudioRenderClient)) return E_NOINTERFACE;
    client_ref(c);
    *out = &((Stream*)c)->render;
    return S_OK;
}
static ULONG STDMETHODCALLTYPE render_release(IAudioRenderClient* r) { return stream_release(STREAM_OF_RENDER(r)); }
static HRESULT STDMETHODCALLTYPE render_get(IAudioRenderClient* r, UINT32 n, BYTE** out)
{
    Stream* s = STREAM_OF_RENDER(r);
    EXPECT(g_com && g_mixer);
    EXPECT(!s->invalid);
    if (gone(s)) return AUDCLNT_E_DEVICE_INVALIDATED;
    if (s->device == &g_dev[0] && g_failure && !strcmp(g_failure, "ReadyBusy")) {
        EXPECT(++s->refusing <= 2);
        if (s->refusing == 2) hold("ReadyBusy");
        return AUDCLNT_E_BUFFER_ERROR;
    }
    if (!g_rejected && (reject("GetBuffer") || hold("ReadyGet"))) {
        s->invalid = 1;
        return AUDCLNT_E_DEVICE_INVALIDATED;
    }
    if (g_rejected < 12 && reject("BufferFull")) return AUDCLNT_E_BUFFER_TOO_LARGE;
    if (g_rejected < 12 && reject("BufferBusy")) return AUDCLNT_E_BUFFER_ERROR;
    if (s->refusing || (!g_rejected && (reject("BufferStuck") || (s->generation && reject("ProbeBuffer"))))) {
        if (!s->refusing && s->generation) {
            EXPECT(s->device->opened == 2);
            g_probe_refused_at = now_ms();
        }
        s->refusing++;
        return AUDCLNT_E_BUFFER_ERROR;
    }
    if (n + padding_of(s) > FRAMES) return AUDCLNT_E_BUFFER_TOO_LARGE;
    *out = (BYTE*)s->buffer;
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE render_put(IAudioRenderClient* r, UINT32 n, DWORD flags)
{
    Stream* s = STREAM_OF_RENDER(r);
    EXPECT(g_com && g_mixer);
    EXPECT(!s->invalid);
    hold("MixerTimeout");
    if (!g_rejected && (reject("ReleaseBuffer") || hold("ReadyRelease"))) {
        s->invalid = 1;
        return AUDCLNT_E_DEVICE_INVALIDATED;
    }
    if (g_check_blocks && s_ports[0].read_index) {
        static double last;
        const double now = now_ms();
        if (last) EXPECT(now - last < 200);
        last = now;
        EXPECT(n == CELL_AUDIO_BLOCK_SAMPLES && flags == 0);
        const float tag = block_tag((LONG)s_ports[0].read_index - 1);
        for (UINT32 i = 0; i < n * 2; i++) EXPECT(s->buffer[i] == tag);
        InterlockedIncrement(&s->device->tagged);
    }
    const UINT32 padding = padding_of(s);
    if (!padding) {                                       /* it ran dry: its clock starts here */
        s->since = now_ms();
        s->written = 0;
    }
    s->written += n;
    InterlockedIncrement(&s->device->blocks);
    InterlockedExchange(&g_writer, GetCurrentThreadId());
    const LONG block = (LONG)(s->buffer[0] * 16384.0f + 0.5f) - 1;
    if (g_check_blocks) {
        EXPECT(s->pending < TAGS);
        s->tags[(s->head + s->pending) % TAGS] = block;
        s->pending++;
        if (s->held || (!g_rejected && (reject("Tail") || reject("StalledTail"))))
            s->held = padding + n;
    }
    if (block >= 0) {
        if (g_last_block >= 0 && block != (g_last_block + 1) % 8192) InterlockedIncrement(&g_lost);
        g_last_block = block;
    }
    return S_OK;
}
static IAudioClientVtbl g_client_vtbl = {
    .AddRef = client_ref, .Release = client_release, .Initialize = client_init, .GetBufferSize = client_size,
    .GetCurrentPadding = client_padding, .Start = client_start, .Stop = client_stop, .SetEventHandle = client_event,
    .GetService = client_service
};
static IAudioRenderClientVtbl g_render_vtbl = { .Release = render_release, .GetBuffer = render_get, .ReleaseBuffer = render_put };

static ULONG STDMETHODCALLTYPE device_keep(IMMDevice* d) { (void)d; return 1; }
static HRESULT STDMETHODCALLTYPE device_activate(IMMDevice* self, REFIID iid, DWORD where, PROPVARIANT* how, void** out)
{
    (void)where; (void)how;
    Device* d = (Device*)self;
    if (!IsEqualIID(iid, &ps3r_IID_IAudioClient)) return E_NOINTERFACE;
    if (d->broken) return AUDCLNT_E_DEVICE_IN_USE;
    Stream* s = (Stream*)calloc(1, sizeof(*s));
    EXPECT(s != NULL);
    s->client.lpVtbl = &g_client_vtbl;
    s->render.lpVtbl = &g_render_vtbl;
    s->volume.lpVtbl = &g_volume_vtbl;
    s->device = d;
    s->generation = d->generation;
    s->refs = 1;
    InterlockedIncrement(&d->streams);
    InterlockedIncrement(&d->opened);
    *out = &s->client;
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE device_id(IMMDevice* self, LPWSTR* out)
{
    const WCHAR* name = ((Device*)self)->name;
    *out = (LPWSTR)CoTaskMemAlloc((wcslen(name) + 1) * sizeof(WCHAR));
    wcscpy(*out, name);
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE device_state_of(IMMDevice* self, DWORD* state)
{
    *state = ((Device*)self)->away ? DEVICE_STATE_UNPLUGGED : DEVICE_STATE_ACTIVE;
    return S_OK;
}
/* The properties of a device: its name for a menu. The one without a name gives a number. */
typedef struct { IPropertyStore com; const WCHAR* name; } Properties;
static volatile LONG g_stores;
static ULONG STDMETHODCALLTYPE store_release(IPropertyStore* p) { free(p); InterlockedDecrement(&g_stores); return 0; }
static HRESULT STDMETHODCALLTYPE store_value(IPropertyStore* p, REFPROPERTYKEY key, PROPVARIANT* v)
{
    static const GUID device = { 0xA45C254E, 0xDF1C, 0x4EFD, { 0x80, 0x20, 0x67, 0xD1, 0x46, 0xA8, 0x50, 0xE0 } };
    EXPECT(IsEqualGUID(&key->fmtid, &device) && key->pid == 14);
    const WCHAR* name = ((Properties*)p)->name;
    if (!name) { v->vt = VT_UI4; v->ulVal = 7; return S_OK; }
    v->vt = VT_LPWSTR;
    v->pwszVal = (LPWSTR)CoTaskMemAlloc((wcslen(name) + 1) * sizeof(WCHAR));
    wcscpy(v->pwszVal, name);
    return S_OK;
}
static IPropertyStoreVtbl g_store_vtbl = { .Release = store_release, .GetValue = store_value };
static HRESULT STDMETHODCALLTYPE device_store(IMMDevice* self, DWORD access, IPropertyStore** out)
{
    static const WCHAR* const names[] = { L"Speakers", L"Kopfh\u00F6rer", NULL, L"USB" };
    EXPECT(access == STGM_READ);
    Properties* p = (Properties*)calloc(1, sizeof *p);
    EXPECT(p != NULL);
    p->com.lpVtbl = &g_store_vtbl;
    p->name = names[(Device*)self - g_dev];
    InterlockedIncrement(&g_stores);
    *out = &p->com;
    return S_OK;
}
static IMMDeviceVtbl g_device_vtbl = { .AddRef = device_keep, .Release = device_keep, .Activate = device_activate, .GetId = device_id,
                                       .GetState = device_state_of, .OpenPropertyStore = device_store };

/* The list of devices: with --devices it hands out the real ones instead. */
static IMMDevice* volatile g_real;
static ULONG STDMETHODCALLTYPE list_release(IMMDeviceEnumerator* e) { (void)e; InterlockedDecrement(&g_enumerators); return 0; }
static HRESULT STDMETHODCALLTYPE list_default(IMMDeviceEnumerator* e, EDataFlow flow, ERole role, IMMDevice** out)
{
    (void)e; (void)role;
    InterlockedIncrement(&g_lookups);
    if (flow != eRender) return E_INVALIDARG;
    if (g_real) { *out = g_real; (*out)->lpVtbl->AddRef(*out); return S_OK; }
    if (reject("ColdStart") || !g_default) return HRESULT_FROM_WIN32(ERROR_NOT_FOUND);
    *out = &g_default->com;
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE list_named(IMMDeviceEnumerator* e, LPCWSTR id, IMMDevice** out)
{
    (void)e;
    for (int i = 0; i < DEVICES; i++)
        if (!wcscmp(g_dev[i].name, id)) { *out = &g_dev[i].com; return S_OK; }
    *out = NULL;
    return HRESULT_FROM_WIN32(ERROR_NOT_FOUND);
}
static HRESULT STDMETHODCALLTYPE list_register(IMMDeviceEnumerator* e, IMMNotificationClient* c)
{
    IMMNotificationClient* again = NULL;
    (void)e;
    EXPECT(c->lpVtbl->QueryInterface(c, &ps3r_IID_IUnknown, NULL) == E_POINTER);
    EXPECT(c->lpVtbl->QueryInterface(c, &ps3r_IID_IUnknown, (void**)&again) == S_OK && again == c);
    EXPECT(again->lpVtbl->Release(again) == 1);
    EXPECT(c->lpVtbl->QueryInterface(c, &ps3r_IID_IMMNotificationClient, (void**)&again) == S_OK && again == c);
    EXPECT(again->lpVtbl->Release(again) == 1);
    EXPECT(c->lpVtbl->QueryInterface(c, &ps3r_IID_IAudioClient, (void**)&again) == E_NOINTERFACE && !again);
    EXPECT(!g_client);
    if (reject("RegisterEndpointNotificationCallback")) return E_FAIL;
    g_client = c;
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE list_unregister(IMMDeviceEnumerator* e, IMMNotificationClient* c)
{
    (void)e;
    EXPECT(g_client == c);
    if (reject("Unregister")) return E_FAIL;
    g_client = NULL;
    return S_OK;
}

/* The enumeration probes never request a device. The menu gets the active ones. */
static int g_menu;
static Device* active_device(UINT i)
{
    for (int d = 0; d < DEVICES; d++) if (!g_dev[d].away && !i--) return &g_dev[d];
    return NULL;
}
static HRESULT STDMETHODCALLTYPE list_item(IMMDeviceCollection* all, UINT i, IMMDevice** out)
{
    (void)all;
    EXPECT(g_menu && active_device(i));
    *out = &active_device(i)->com;
    return S_OK;
}
static ULONG STDMETHODCALLTYPE list_done(IMMDeviceCollection* all) { (void)all; return 0; }
static HRESULT STDMETHODCALLTYPE list_count(IMMDeviceCollection* all, UINT* n)
{
    (void)all;
    if (g_menu) { for (*n = 0; active_device(*n);) ++*n; return S_OK; }
    if (reject("--count-failed")) return E_FAIL;
    EXPECT(reject("--no-devices"));
    *n = 0;
    return S_OK;
}
static HRESULT STDMETHODCALLTYPE list_active(IMMDeviceEnumerator* e, EDataFlow flow, DWORD state, IMMDeviceCollection** all)
{
    static IMMDeviceCollectionVtbl methods = { .GetCount = list_count, .Item = list_item, .Release = list_done };
    static IMMDeviceCollection empty = { &methods };
    (void)e;
    EXPECT(flow == eRender && state == DEVICE_STATE_ACTIVE);
    if (reject("--enum-failed")) return E_FAIL;
    *all = &empty;
    return S_OK;
}
static IMMDeviceEnumeratorVtbl g_list_vtbl = {
    .Release = list_release, .GetDevice = list_named, .GetDefaultAudioEndpoint = list_default, .EnumAudioEndpoints = list_active,
    .RegisterEndpointNotificationCallback = list_register, .UnregisterEndpointNotificationCallback = list_unregister
};
static IMMDeviceEnumerator g_list = { &g_list_vtbl };

static HRESULT WINAPI make_devices(REFCLSID cls, IUnknown* outer, DWORD where, REFIID iid, void** out)
{
    (void)outer; (void)where;
    EXPECT(IsEqualCLSID(cls, &ps3r_CLSID_MMDeviceEnumerator) && IsEqualIID(iid, &ps3r_IID_IMMDeviceEnumerator));
    if (s_mix_thread_running || g_menu) EXPECT(g_com && !g_mixer);
    if (reject("--no-enumerator")) return E_FAIL;
    InterlockedIncrement(&g_enumerators);
    *out = &g_list;
    return S_OK;
}

/* What Windows does when the default device changes: one call for each role. */
static void announce(EDataFlow flow, const WCHAR* id)
{
    IMMNotificationClient* c = g_client;
    if (!c) return;
    if (reject("MissedNotification")) return;
    for (int role = eConsole; role <= eCommunications; role++) c->lpVtbl->OnDefaultDeviceChanged(c, flow, (ERole)role, id);
}
static void choose(Device* d) { g_default = d; announce(eRender, d ? d->name : NULL); }

static LONG open_streams(void)
{
    LONG n = 0;
    for (int i = 0; i < DEVICES; i++) n += g_dev[i].streams;
    return n;
}

static void fault_case(const char* operation)
{
    Device *a = &g_dev[0], *b = &g_dev[1];
    const int registration = !strcmp(operation, "RegisterEndpointNotificationCallback");
    g_default = a;
    g_check_blocks = 1;
    if (registration) g_failure = operation;
    start_guest();
    UNTIL(a->tagged > 20, 1500);
    EXPECT(a->opened == 1 && a->streams == 1);
    if (registration) {
        EXPECT(g_rejected == 1 && !g_client);
        UNTIL(!g_enumerators, 500);

        /* No callback is available. The next failed registration must still find B. */
        const LONG before = a->tagged;
        g_default = b;
        UNTIL(g_rejected >= 2 && !g_enumerators, 2000);
        EXPECT(b->opened == 1);
        EXPECT(a->tagged > before + 20);
        UNTIL(b->tagged > 20 && !a->streams && !g_enumerators, 1500);
        EXPECT(!g_client && b->streams == 1);
        g_failure = NULL;
        UNTIL(g_client, 2000);
        const LONG recovered = b->tagged;
        UNTIL(b->tagged > recovered + 20, 1000);
        EXPECT(g_enumerators == 1 && b->opened == 1 && a->opened == 1);

        /* The recovered callback must also work. */
        const LONG back = a->tagged;
        g_default = a;
        g_client->lpVtbl->OnDefaultDeviceChanged(g_client, eRender, eConsole, a->name);
        UNTIL(a->tagged > back + 20 && !b->streams, 1500);
        EXPECT(a->opened == 2 && a->streams == 1);
    } else {
        EXPECT(g_client);
        g_failure = operation;
        /* Send one message. No second message can help a failed open recover. */
        g_default = b;
        g_client->lpVtbl->OnDefaultDeviceChanged(g_client, eRender, eConsole, b->name);
        /* Wait for cleanup of the failed open, or for a wrong handoff to close A. */
        UNTIL(g_rejected && (!g_enumerators || !a->streams), 1500);
        EXPECT(!b->streams);
        EXPECT(!g_client && !b->blocks && b->opened == 1);
        const LONG before = a->tagged;
        UNTIL(a->tagged > before + 20, 1000);
        EXPECT(a->opened == 1 && a->streams == 1);
        g_failure = NULL;
        UNTIL(b->tagged > 20 && !a->streams, 2500);
        EXPECT(b->opened == 2 && b->streams == 1);
    }
    EXPECT(g_client && g_enumerators == 1);
    EXPECT(cellAudioQuit() == CELL_OK);
    EXPECT(!g_lost);
    EXPECT(!open_streams() && !g_enumerators && !g_client);
}

static void check_closed(void)
{
    EXPECT(!g_handles);
    EXPECT(!open_streams() && !g_enumerators && !g_client);
    EXPECT(!s_device_wake && !s_device_thread && !s_mix_thread);
}

static void check_clock(void)
{
    UNTIL(g_events >= 5, 1000);
    const LONG before = g_events;
    const double t = now_ms();
    UNTIL(g_events >= before + 24, 500);
    EXPECT(now_ms() - t > 90);
}

static void startup_case(const char* operation)
{
    Device* a = &g_dev[0];
    g_default = a;
    g_failure = operation;
    if (!strcmp(operation, "MixerThread")) {
        EXPECT(cellAudioInit() == CELL_AUDIO_ERROR_AUDIOSYSTEM);
        EXPECT(cellAudioQuit() == CELL_AUDIO_ERROR_NOT_INIT);
        EXPECT(!g_workers);
    } else {
        start_guest();
        UNTIL(g_rejected, 1000);
        if (!strcmp(operation, "AlreadyCOM") || !strcmp(operation, "Polling")) {
            UNTIL(a->blocks > 20, 1500);
            if (!strcmp(operation, "Polling"))
                EXPECT(a->opened == 2 && a->streams == 1 && !s_out->event);
            else EXPECT(g_rejected == 2);
        } else {
            check_clock();
            EXPECT(!a->opened && !g_client);
            if (!strcmp(operation, "DeviceWait") || !strcmp(operation, "ColdStart")) {
                EXPECT(g_rejected == 1);
                g_failure = NULL;
                UNTIL(a->blocks > 20, 2000);
            } else {
                EXPECT(!g_lookups);
                if (!strcmp(operation, "DeviceWake") || !strcmp(operation, "MixerCOM"))
                    EXPECT(!g_workers);
            }
        }
        EXPECT(cellAudioQuit() == CELL_OK);
    }
    check_closed();
    g_failure = NULL;
    const LONG before = a->blocks;
    start_guest();
    UNTIL(a->blocks > before + 20, 1500);
    EXPECT(cellAudioQuit() == CELL_OK);
}

/* The padding probe still reports room after a write error. Only a
 * replacement stream can accept packets after a terminal error. */
static void write_case(const char* operation)
{
    Device* a = &g_dev[0];
    const int transient = !strcmp(operation, "BufferFull") || !strcmp(operation, "BufferBusy");
    const int probe = !strcmp(operation, "ProbeBuffer");
    const int consumed = !transient && strcmp(operation, "GetCurrentPadding") &&
                         strcmp(operation, "OutputWait") && strcmp(operation, "PaddingStuck");
    g_check_blocks = transient;
    g_default = a;
    start_guest();
    if (transient) UNTIL(a->tagged > 20, 1500);
    else UNTIL(a->blocks > 20, 1500);
    const double t = now_ms();
    g_failure = operation;
    UNTIL(g_rejected == (transient ? 12 : 1), 1000);
    if (transient) EXPECT(now_ms() - t >= 50);
    if (probe) check_clock();
    const LONG before = a->blocks;
    UNTIL(a->blocks > before + 20, 1500);
    if (probe) EXPECT(a->opened == 3 && a->streams == 1);
    else EXPECT(a->opened == (transient ? 1 : 2) && a->streams == 1);
    EXPECT(cellAudioQuit() == CELL_OK);
    if (transient) {
        EXPECT(!a->gaps);
        EXPECT(a->played == a->tagged && a->played > 40);
        EXPECT(!g_lost);
    }
    EXPECT(g_audio_dropped == (unsigned long long)consumed * g_rejected * CELL_AUDIO_BLOCK_SAMPLES);
}

/* Freeze a call on A. Publish B, then fail the call and lose the only
 * return signal. B must play without waiting for the worker's next poll. */
static void ready_case(const char* operation)
{
    Device *a = &g_dev[0], *b = &g_dev[1];
    const int released = !strcmp(operation, "ReadyRelease");
    g_default = a;
    g_check_blocks = 1;
    g_gate = CreateEventW(NULL, TRUE, FALSE, NULL);
    EXPECT(g_gate);
    start_guest();
    UNTIL(a->tagged > 20, 1500);
    g_failure = operation;
    UNTIL(g_rejected, 500);
    const LONG next = g_events;
    const LONG waits = g_waits;
    g_default = b;
    EXPECT(g_client->lpVtbl->OnDefaultDeviceChanged(g_client, eRender, eConsole, b->name) == S_OK);
    UNTIL(s_out_next && g_waits > waits, 1000);
    InterlockedExchange(&g_miss_return, 1);
    EXPECT(SetEvent(g_gate));
    UNTIL(b->tagged >= 8, 500);
    EXPECT(!g_miss_return);
    EXPECT(cellAudioQuit() == CELL_OK);
    CloseHandle(g_gate);
    EXPECT(b->first_played == (next + released) % 8192);
    EXPECT(b->played == b->tagged && !b->gaps);
    EXPECT(g_lost == released);
    EXPECT(g_audio_dropped == (unsigned long long)released * CELL_AUDIO_BLOCK_SAMPLES);
    EXPECT(a->opened == 1 && b->opened == 1);
}

static void repeat_case(const char* operation)
{
    Device *a = &g_dev[0], *b = &g_dev[1];
    const int full = !strcmp(operation, "RepeatFull");
    g_default = a;
    if (full) a->speed = 0;
    g_failure = operation;
    start_guest();
    UNTIL(g_rejected >= 2 && !a->streams, 1500);
    choose(a);  /* More notifications must not bypass the delay. */
    check_clock();
    if (!strcmp(operation, "RetryStart")) {
        UNTIL(a->blocks > 20, 2800);
        EXPECT(a->opened == 4 && a->streams == 1 && g_rejected == 3);
    } else if (strcmp(operation, "RetryQuit")) {
        UNTIL(g_rejected >= 3 && !a->streams, 1800);
        EXPECT(a->opened == 3);
        if (full) {
            /* The same device recovers without a notification. */
            a->speed = 1;
            g_failure = NULL;
            const LONG before = a->blocks;
            UNTIL(a->blocks > before + 20, 1800);
            EXPECT(a->opened == 4);
        } else {
            choose(b);
            UNTIL(b->blocks > 20, 500);
            EXPECT(a->opened == 3 && !a->streams);
        }
    }
    EXPECT(cellAudioQuit() == CELL_OK);
}

static void tail_case(const char* operation)
{
    Device *a = &g_dev[0], *b = &g_dev[1];
    g_default = a;
    g_check_blocks = 1;
    start_guest();
    UNTIL(a->tagged > 20, 1500);
    g_failure = operation;
    UNTIL(g_rejected, 500);
    choose(b);
    UNTIL(!a->streams, 1000);
    UNTIL(b->tagged > 20, 1000);
    EXPECT(cellAudioQuit() == CELL_OK);
    if (!strcmp(operation, "Tail")) {
        EXPECT(a->played == a->tagged);
        EXPECT((a->last_played + 1) % 8192 == b->first_played);
    } else {
        EXPECT(a->played < a->tagged);
        EXPECT(g_tail_probes > 1);
    }
    EXPECT(g_tail_probes && !a->gaps && !b->gaps);
    EXPECT(b->played == b->tagged);
    EXPECT(!g_lost && !g_audio_dropped);
}

static HRESULT notify(IMMNotificationClient* listener)
{
    g_notifying = 1;
    HRESULT hr = listener->lpVtbl->OnDefaultDeviceChanged(listener, eRender, eConsole, NULL);
    g_notifying = 0;
    return hr;
}

static unsigned __stdcall notify_thread(void* arg)
{
    EXPECT(notify((IMMNotificationClient*)arg) == S_OK);
    return 0;
}

static void shutdown_case(const char* operation)
{
    Device *a = &g_dev[0], *b = &g_dev[1];
    g_default = a;
    start_guest();
    UNTIL(a->blocks > 20, 1500);
    IMMNotificationClient* listener = g_client;
    EXPECT(listener);
    g_gate = CreateEventW(NULL, TRUE, FALSE, NULL);
    EXPECT(g_gate);
    g_failure = operation;
    if (!strcmp(operation, "Unregister")) {
        EXPECT(cellAudioQuit() == CELL_OK);
        EXPECT(g_rejected == 1 && g_client == listener);
        const HRESULT hr = notify(listener);
        EXPECT(!g_signals);
        EXPECT(hr == S_OK);
        g_client = NULL; /* End delivery by the test enumerator. */
    } else if (!strcmp(operation, "CallbackSignal") || !strcmp(operation, "MissedNotification")) {
        EXPECT(g_waits);
        if (!strcmp(operation, "CallbackSignal")) {
            g_default = b;
            EXPECT(notify(listener) == HRESULT_FROM_WIN32(ERROR_INVALID_HANDLE));
            EXPECT(g_signals == 1);
        } else choose(b);
        UNTIL(b->blocks > 20 && !a->streams, 1800);
        EXPECT(g_lookups <= 4);
        EXPECT(cellAudioQuit() == CELL_OK);
    } else if (!strcmp(operation, "ReturnSignal")) {
        EXPECT(g_waits);
        InterlockedIncrement(&a->generation);
        UNTIL(g_rejected, 500);
        const LONG before = a->blocks;
        UNTIL(a->opened == 2 && a->blocks > before + 20, 1800);
        EXPECT(a->streams == 1 && g_lookups <= 3);
        EXPECT(cellAudioQuit() == CELL_OK);
    } else if (!strcmp(operation, "ShutdownSignal")) {
        EXPECT(g_waits);
        EXPECT(cellAudioQuit() == CELL_OK);
    } else {
        HANDLE callback = NULL;
        const int mixer = !strcmp(operation, "MixerTimeout") || !strcmp(operation, "MixerJoin");
        if (!strcmp(operation, "CallbackQuit")) {
            callback = (HANDLE)_beginthreadex(NULL, 0, notify_thread, listener, 0, NULL);
            EXPECT(callback);
        }
        if (!strcmp(operation, "DeviceTimeout")) choose(b);
        if (strcmp(operation, "MixerJoin") && strcmp(operation, "DeviceJoin"))
            UNTIL(g_rejected, 1500);
        EXPECT(cellAudioQuit() == CELL_AUDIO_ERROR_AUDIOSYSTEM);
        EXPECT(g_rejected == 1);
        EXPECT(cellAudioInit() == CELL_AUDIO_ERROR_ALREADY_INIT);
        EXPECT(s_device_wake && s_device_thread && s_ports[0].buffer == g_ring);
        if (mixer) EXPECT(s_mix_thread && a->streams && g_client);
        if (callback) EXPECT(g_signals == 1 && g_client);
        if (!strcmp(operation, "DeviceTimeout")) EXPECT(b->streams == 1);
        EXPECT(SetEvent(g_gate));
        if (callback) {
            EXPECT(WaitForSingleObject(callback, 1000) == WAIT_OBJECT_0);
            CloseHandle(callback);
        }
        EXPECT(cellAudioQuit() == CELL_OK);
    }
    CloseHandle(g_gate);
    check_closed();
    g_failure = NULL;
    g_default = a;
    const LONG before = a->blocks;
    start_guest();
    UNTIL(a->blocks > before + 20, 1500);
    EXPECT(cellAudioQuit() == CELL_OK);
}

static void story(void)
{
    Device *a = &g_dev[0], *b = &g_dev[1], *c = &g_dev[2], *d = &g_dev[3];

    /* 1. The device that is the default at the start. */
    g_default = a;
    start_guest();
    UNTIL(a->blocks > 40, 1500);
    EXPECT(a->streams == 1 && a->opened == 1 && open_streams() == 1);

    /* 2. Another one is chosen; it opens slowly. The game's blocks go on on
     *    the old one meanwhile, and none is lost, doubled or late. */
    b->slow_ms = 400;
    g_lost = 0; g_longest_gap = 0;
    LONG before = a->blocks;
    choose(b);
    UNTIL(b->blocks > 0, 1500);
    EXPECT(a->blocks - before > 40);
    before = a->blocks;
    UNTIL(b->blocks > 40 && a->streams == 0, 1500);
    EXPECT(a->blocks == before && b->streams == 1 && b->opened == 1);
    EXPECT(g_lost == 0);
    EXPECT(g_longest_gap < 200);
    b->slow_ms = 0;

    /* 3. News that change nothing: same device, a microphone, a property. */
    LONG looks = g_lookups;
    announce(eRender, b->name);
    UNTIL(g_lookups > looks, 500);
    Sleep(60);
    looks = g_lookups;
    const PROPERTYKEY key = { { 0 }, 0 };
    announce(eCapture, L"microphone");
    g_client->lpVtbl->OnPropertyValueChanged(g_client, b->name, key);
    g_client->lpVtbl->OnDeviceStateChanged(g_client, a->name, DEVICE_STATE_ACTIVE);
    g_client->lpVtbl->OnDeviceAdded(g_client, a->name);
    g_client->lpVtbl->OnDeviceRemoved(g_client, a->name);
    Sleep(60);
    EXPECT(g_lookups == looks && b->opened == 1 && b->streams == 1);

    /* 4. Unplugged, and no other device there: the game's blocks go on by the
     *    clock at the same rate, although the device's clock ran fast. */
    b->speed = 1.5;
    Sleep(800);
    /* Start a fresh wait. The fast return must beat the one-second poll. */
    before = g_waits;
    g_client->lpVtbl->OnDefaultDeviceChanged(g_client, eRender, eConsole, b->name);
    UNTIL(g_waits > before, 500);
    g_longest_gap = 0;
    g_default = NULL;
    InterlockedIncrement(&b->generation);
    UNTIL(b->streams == 0, 500);
    LONG   events = g_events;
    double t = now_ms();
    Sleep(1500);
    const double rate = (g_events - events) * 1000.0 / (now_ms() - t);
    EXPECT(rate > 150 && rate < 200);
    EXPECT(g_longest_gap < 200);
    EXPECT(open_streams() == 0);

    /* 5. A device appears without news of it, at another format, and only
     *    after it could not be opened at first. */
    c->needs_convert = 1;
    c->broken = 1;
    g_default = c;
    Sleep(1200);
    EXPECT(c->blocks == 0);
    c->broken = 0;
    UNTIL(c->blocks > 40, 2500);
    EXPECT(c->streams == 1);

    /* 6. The same device gets another format: Windows ends the stream. */
    before = c->opened;
    InterlockedIncrement(&c->generation);
    UNTIL(c->opened == before + 1 && c->streams == 1, 1500);
    before = c->blocks;
    UNTIL(c->blocks > before + 40, 1500);

    /* 7. One that cannot wake us by event. */
    d->no_events = 1;
    choose(d);
    UNTIL(d->blocks > 40 && c->streams == 0, 1500);
    EXPECT(s_out->event == NULL);
    EXPECT(d->opened == 2 && d->streams == 1);

    /* 8. Back and forth faster than a device opens: the last choice counts. */
    a->slow_ms = b->slow_ms = 40;
    b->speed = 1;
    for (int i = 0; i < 12; i++) { choose(i & 1 ? a : b); Sleep(i * 7); }
    UNTIL(a->streams == 1 && open_streams() == 1, 2500);
    a->slow_ms = b->slow_ms = 0;                /* and faster than a block is played */
    /* Two outputs in a row, with no block between them: the mixing thread cannot
     * take the first before the second replaces it. Each choice waits until the
     * device thread opens that device. A slow PC makes all choices before the
     * thread looks, and then the thread sees the last choice only. */
    for (int i = 0; i < 64; i++) {
        Device* const next = i & 1 ? a : b;
        const LONG opened = next->opened;
        choose(next);
        for (double end = now_ms() + 1500; next->opened == opened && now_ms() < end;) SwitchToThread();
        EXPECT(next->opened == opened + 1);
    }
    UNTIL(a->streams == 1 && open_streams() == 1, 2500);
    before = a->blocks;
    UNTIL(a->blocks > before + 40, 1500);

    /* 9. The game closes its sound and opens it again. */
    EXPECT(cellAudioQuit() == CELL_OK);
    EXPECT(open_streams() == 0 && g_enumerators == 0 && !g_client);
    before = a->blocks;
    start_guest();
    UNTIL(a->blocks > before + 40, 1500);
    EXPECT(cellAudioQuit() == CELL_OK);
    EXPECT(open_streams() == 0 && g_enumerators == 0 && !g_client);
}

/* The player chooses an output. Each step must come sooner than the look that
 * the device thread takes each second. */
#define SOON(d) UNTIL((d)->streams == 1 && open_streams() == 1, 700)
static void fresh_wait(void)
{
    /* The thread has handled all news and begins another second. */
    Sleep(60);
    const LONG waits = g_waits;
    UNTIL(g_waits > waits, 1500);
}
static void output_case(void)
{
    Device *a = &g_dev[0], *b = &g_dev[1], *c = &g_dev[2], *d = &g_dev[3];
    g_default = a;
    /* 1. AUDIO_OUTPUT at the start, not the default one. */
    _putenv("AUDIO_OUTPUT={monitor}");
    start_guest();
    UNTIL(c->blocks > 40, 1500);
    EXPECT(c->streams == 1 && !a->opened);
    _putenv("AUDIO_OUTPUT={headset}");   /* it counts once */

    /* 2. Windows takes another default one: the chosen one plays on. */
    fresh_wait();
    LONG looks = g_lookups;
    choose(d);
    Sleep(60);
    EXPECT(c->streams == 1 && open_streams() == 1 && !d->opened && g_lookups == looks);

    /* 3. Another choice in the menu, without news from Windows. */
    fresh_wait();
    cellAudio_choose_output("{headset}");
    SOON(b);

    /* 4. The chosen one goes: the default one plays. It comes back: it plays. */
    fresh_wait();
    b->away = 1;
    InterlockedIncrement(&b->generation);
    g_client->lpVtbl->OnDeviceStateChanged(g_client, b->name, DEVICE_STATE_UNPLUGGED);
    SOON(d);
    fresh_wait();
    looks = g_lookups;
    g_client->lpVtbl->OnDeviceStateChanged(g_client, a->name, DEVICE_STATE_ACTIVE);
    g_client->lpVtbl->OnDeviceStateChanged(g_client, NULL, DEVICE_STATE_ACTIVE);
    Sleep(60);
    EXPECT(g_lookups == looks);          /* news of another device */
    b->away = 0;
    g_client->lpVtbl->OnDeviceStateChanged(g_client, b->name, DEVICE_STATE_ACTIVE);
    SOON(b);

    /* 5. One that is not there, then the default one again. */
    fresh_wait();
    cellAudio_choose_output("{gone}");
    SOON(d);
    cellAudio_choose_output("{speakers}");
    SOON(a);
    fresh_wait();
    cellAudio_choose_output("");
    SOON(d);
    cellAudio_choose_output("{speakers}");
    SOON(a);
    cellAudio_choose_output(NULL);
    SOON(d);

    /* 6. The list for the menu: names and ids of the devices that can play and have a name. */
    CellAudioOutputName list[4];
    g_menu = 1;
    EXPECT(cellAudio_list_outputs(list, 4) == 3);
    EXPECT(!strcmp(list[0].name, "Speakers") && !strcmp(list[0].id, "{speakers}"));
    EXPECT(!strcmp(list[1].name, "Kopfh\xC3\xB6rer") && !strcmp(list[1].id, "{headset}"));
    EXPECT(!strcmp(list[2].name, "USB") && !strcmp(list[2].id, "{usb}"));
    a->away = 1;
    EXPECT(cellAudio_list_outputs(list, 4) == 2 && !strcmp(list[0].id, "{headset}"));
    EXPECT(cellAudio_list_outputs(list, 1) == 1);
    a->away = 0;
    EXPECT(!g_stores && g_enumerators == 1 && !g_com);
    g_menu = 0;

    /* 7. The choice stays when the game opens its sound again. */
    cellAudio_choose_output("{headset}");
    SOON(b);
    EXPECT(cellAudioQuit() == CELL_OK);
    EXPECT(!open_streams() && !g_enumerators && !g_client);
    cellAudio_choose_output("{monitor}");   /* nobody listens now */
    const LONG before = c->blocks;
    start_guest();
    UNTIL(c->blocks > before + 40, 1500);
    EXPECT(cellAudioQuit() == CELL_OK);
    EXPECT(!open_streams() && !g_enumerators && !g_client);
}

static HRESULT active_outputs(CreateInstanceFn create, IMMDeviceCollection** all, UINT* n)
{
    IMMDeviceEnumerator* e = NULL;
    HRESULT hr = create(&ps3r_CLSID_MMDeviceEnumerator, NULL, CLSCTX_ALL,
                        &ps3r_IID_IMMDeviceEnumerator, (void**)&e);
    if (FAILED(hr)) return hr;
    hr = e->lpVtbl->EnumAudioEndpoints(e, eRender, DEVICE_STATE_ACTIVE, all);
    e->lpVtbl->Release(e);
    if (FAILED(hr)) return hr;
    return (*all)->lpVtbl->GetCount(*all, n);
}

/* The real devices of this PC, in silence. No setting is touched: only our
 * list says which one is the default. */
static void real_devices(HRESULT status, IMMDeviceCollection* all, UINT n)
{
    EXPECT(SUCCEEDED(status));
    printf("%u real output devices\n", n);
    EXPECT(n > 0);
    IMMDevice** devices = calloc(n, sizeof(*devices));
    EXPECT(devices);
    for (UINT i = 0; i < n; i++)
        EXPECT(SUCCEEDED(all->lpVtbl->Item(all, i, &devices[i])));
    g_silent = 1;
    g_real = devices[0];
    start_guest();
    AudioOutput* volatile* const out = &s_out;
    UNTIL(*out != NULL, 5000);
    for (UINT i = 1; i <= 2 * n; i++) {
        AudioOutput* const old = *out;
        LONG   events = g_events;
        double t = now_ms();
        g_longest_gap = 0;
        g_real = devices[i % n];
        announce(eRender, L"");
        if (n > 1) UNTIL(*out && *out != old, 5000);
        const double over = now_ms() - t;
        Sleep(1000);
        printf("device %u: changed over after %.0f ms, %.1f blocks/s, longest gap %.1f ms\n",
               i % n, over, (g_events - events) * 1000.0 / (now_ms() - t), g_longest_gap);
        EXPECT(*out && (g_events - events) * 1000.0 / (now_ms() - t) > 175);
    }
    EXPECT(cellAudioQuit() == CELL_OK);
    g_real = NULL;
    for (UINT i = 0; i < n; i++) devices[i]->lpVtbl->Release(devices[i]);
    free(devices);
}

int main(int argc, char** argv)
{
    static const WCHAR* const names[DEVICES] = { L"{speakers}", L"{headset}", L"{monitor}", L"{usb}" };
    timeBeginPeriod(1);
    g_mute = getenv("AUDIO_MUTE") != NULL;
    for (int i = 0; i < DEVICES; i++) {
        g_dev[i].com.lpVtbl = &g_device_vtbl;
        g_dev[i].name = names[i];
        g_dev[i].speed = 1;
    }
    if (argc == 1) {
        story();
    } else if (argc == 2 && !strcmp(argv[1], "--output")) {
        output_case();
    } else if (argc == 3 && !strcmp(argv[1], "--fault")) {
        fault_case(argv[2]);
    } else if (argc == 3 && !strcmp(argv[1], "--startup")) {
        startup_case(argv[2]);
    } else if (argc == 3 && !strcmp(argv[1], "--write")) {
        write_case(argv[2]);
    } else if (argc == 3 && !strcmp(argv[1], "--ready")) {
        ready_case(argv[2]);
    } else if (argc == 3 && !strcmp(argv[1], "--repeat")) {
        repeat_case(argv[2]);
    } else if (argc == 3 && !strcmp(argv[1], "--tail")) {
        tail_case(argv[2]);
    } else if (argc == 3 && !strcmp(argv[1], "--shutdown")) {
        shutdown_case(argv[2]);
    } else {
        EXPECT(argc == 2);
        const int real = !strcmp(argv[1], "--devices");
        IMMDeviceCollection* all = NULL;
        UINT n = 1;   /* An empty collection must overwrite this. */
        if (real) EXPECT(SUCCEEDED(CoInitializeEx(NULL, COINIT_MULTITHREADED)));
        else g_failure = argv[1];
        const HRESULT status = active_outputs(real ? CoCreateInstance : make_devices, &all, &n);
        if (!real) {
            EXPECT(g_rejected == 1 && !g_enumerators);
            EXPECT(status == (!strcmp(argv[1], "--no-devices") ? S_OK : E_FAIL));
        }
        real_devices(status, all, n);
        all->lpVtbl->Release(all);
        CoUninitialize();
    }
    check_closed();
    puts("PASS audio output follows the default device");
    return 0;
}
