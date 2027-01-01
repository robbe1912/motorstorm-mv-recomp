/* The window that follows the user: how it covers the monitor, and the shape of
 * the picture.
 *
 * RSX_DISPLAY_MODE=windowed|borderless|exclusive and RSX_ASPECT=<w>:<h> choose
 * both at the start. A host that calls rsx_d3d12_allow_window_change() before
 * the start can change them while the title runs. Each of the three makes the
 * window a "fitted" one: the display buffer has the size of the picture in the
 * window, and nothing scales it after the last draw. The picture keeps its
 * shape; a window of another shape is black beside it. Without them the
 * display buffer has the size that RSX_RES_SCALE gives, and DXGI stretches it
 * over the window.
 *
 * borderless: a window without a border that covers its monitor.
 * exclusive: the same window, and the monitor belongs to the swap chain while
 * the window is in front. DXGI takes it away when the user turns to another
 * window, and gets asked again when they come back. The swap chain does not
 * have the flag for a change of the mode, so the monitor keeps its resolution
 * and rate in both.
 *
 * The thread that draws owns the window. rsx_d3d12_set_display_mode and
 * rsx_d3d12_set_aspect may come from any thread; it takes them with the next
 * window messages, and the next batch of draws makes the new buffers. */
#include "rsx_window_fit.h"

static void wait_for_gpu_required(void);

static struct {
    int fit;                                  /* a fitted window */
    rsx_window_mode mode;                     /* chosen */
    int fullscreen;                           /* the window covers its monitor */
    int exclusive;                            /* the monitor belongs to the swap chain */
    int refused;                              /* DXGI said no: not again before the user comes back to the window */
    int stale;                                /* the swap chain changed its state: it must get new buffers */
    WINDOWPLACEMENT before;                   /* of the window that fullscreen replaced, and its shape */
    rsx_window_shape before_shape;
    int check;                                /* the window or a monitor changed: does fullscreen still cover it? */
    u32 client_w, client_h;                   /* the client of the window; 0: not known yet */
    u32 lines;                                /* the lines that the user chose for a normal window */
    u32 own_lines;                            /* what window_client made of them; 0: the user changed it since */
    rsx_window_shape shape;                   /* of the picture, chosen */
    rsx_window_rect picture;                  /* in the client; w is 0 before the first fit */
    u32 fitted_w, fitted_h;                   /* the client and the shape of that fit */
    rsx_window_shape fitted_shape;
    ID3D12Resource* buffers[FRAME_COUNT];     /* the buffers of the swap chain, when the picture has buffers of its own */
    volatile LONG mode_next;                  /* asked for: 0 nothing, or the mode + 1 */
    volatile LONG shape_next;                 /* asked for: 0 nothing, or w << 16 | h */
    volatile LONG aspect;                     /* w / h of a picture with another shape than the title's, a float; or 0 */
} s_window;

void rsx_d3d12_allow_window_change(void) { s_window.fit = 1; }
/* -1: no mode or shape, or the start turned the fitted window off. */
int rsx_d3d12_set_display_mode(const char* text)
{
    rsx_window_mode mode;
    if (!s_window.fit || rsx_window_mode_parse(text, &mode) < 1) return -1;
    InterlockedExchange(&s_window.mode_next, (LONG)mode + 1);
    return 0;
}
int rsx_d3d12_set_aspect(const char* text)
{
    rsx_window_shape shape;
    if (!s_window.fit || rsx_window_shape_parse(text, &shape) < 1) return -1;
    InterlockedExchange(&s_window.shape_next, (LONG)(shape.w << 16 | shape.h));
    return 0;
}
/* For the camera of the title: the width of the picture through its height, or
 * 0 while the picture has the shape of the title's display. */
float rsx_d3d12_picture_aspect(void)
{
    const LONG bits = InterlockedCompareExchange(&s_window.aspect, 0, 0);
    float aspect;
    memcpy(&aspect, &bits, sizeof aspect);
    return aspect;
}

/* The shape of the picture as two numbers, for the title's own shape too. */
static rsx_window_shape window_shape(void)
{
    const rsx_window_shape title = {s_d3d.width, s_d3d.height};
    return s_window.shape.h ? s_window.shape : title;
}

/* The window has another client. The lines of a normal window are the choice of
 * the user, unless window_client gave them. */
static void window_sized(u32 w, u32 h, int zoomed)
{
    s_window.client_w = w;
    s_window.client_h = h;
    s_window.check = 1;
    if (s_window.fullscreen || zoomed || !h || h == s_window.own_lines) return;
    s_window.lines = h;
    s_window.own_lines = 0;
}

/* A normal window gets the shape of the picture at the lines that the user
 * chose, and is made smaller when its monitor has less room. The next shape
 * starts from the chosen lines again. The middle of its upper edge stays. */
static void window_client(void)
{
    const HWND hwnd = s_d3d.hwnd;
    const u32 lines = s_window.lines;
    MONITORINFO monitor;
    RECT window, client;
    monitor.cbSize = sizeof monitor;
    if (!hwnd || !lines || s_window.fullscreen || IsZoomed(hwnd) || IsIconic(hwnd) ||
        !GetMonitorInfoA(MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST), &monitor) ||
        !GetWindowRect(hwnd, &window) || !GetClientRect(hwnd, &client)) return;
    const RECT room = monitor.rcWork;
    const LONG edge_w = window.right - window.left - client.right, edge_h = window.bottom - window.top - client.bottom;
    const LONG most_w = room.right - room.left - edge_w, most_h = room.bottom - room.top - edge_h;
    const rsx_window_rect want = rsx_window_client(lines, window_shape(), most_w > 0 ? (u32)most_w : 1u, most_h > 0 ? (u32)most_h : 1u);
    if ((LONG)want.w == client.right && (LONG)want.h == client.bottom) return;
    const LONG w = (LONG)want.w + edge_w, h = (LONG)want.h + edge_h;
    LONG x = (window.left + window.right - w) / 2, y = window.top;
    if (x + w > room.right) x = room.right - w;
    if (y + h > room.bottom) y = room.bottom - h;
    if (x < room.left) x = room.left;
    if (y < room.top) y = room.top;
    s_window.own_lines = want.h;
    SetWindowPos(hwnd, NULL, (int)x, (int)y, (int)w, (int)h, SWP_NOZORDER | SWP_NOOWNERZORDER | SWP_NOACTIVATE);
}

static void window_fullscreen(int on)
{
    const HWND hwnd = s_d3d.hwnd;
    if (!hwnd || on == s_window.fullscreen) return;
    const LONG_PTR shown = GetWindowLongPtrA(hwnd, GWL_STYLE) & WS_VISIBLE;
    if (on) {
        MONITORINFO monitor;
        monitor.cbSize = sizeof monitor;
        s_window.before.length = sizeof s_window.before;
        if (!GetWindowPlacement(hwnd, &s_window.before) ||
            !GetMonitorInfoA(MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST), &monitor)) return;
        s_window.before_shape = s_window.shape;
        s_window.fullscreen = 1;
        SetWindowLongPtrA(hwnd, GWL_STYLE, (LONG_PTR)WS_POPUP | shown);
        SetWindowPos(hwnd, HWND_TOP, monitor.rcMonitor.left, monitor.rcMonitor.top,
                     monitor.rcMonitor.right - monitor.rcMonitor.left, monitor.rcMonitor.bottom - monitor.rcMonitor.top,
                     SWP_NOOWNERZORDER | SWP_FRAMECHANGED);
    } else {
        SetWindowLongPtrA(hwnd, GWL_STYLE, WS_OVERLAPPEDWINDOW | shown);
        SetWindowPlacement(hwnd, &s_window.before);
        SetWindowPos(hwnd, NULL, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOOWNERZORDER | SWP_FRAMECHANGED);
        s_window.fullscreen = 0;   /* now: its sizes on the way are no choice of the user */
        if (s_window.shape.w != s_window.before_shape.w || s_window.shape.h != s_window.before_shape.h) window_client();
    }
    fprintf(stderr, "[WINDOW] %s, client %ux%u\n", on ? "fullscreen" : "normal window", s_window.client_w, s_window.client_h);
}

/* A fullscreen window covers its monitor: also after that got another
 * resolution or went away, and on another monitor that the user moved the
 * window to. In exclusive fullscreen the window belongs to DXGI. */
static void window_cover(void)
{
    const HWND hwnd = s_d3d.hwnd;
    MONITORINFO monitor;
    RECT window;
    monitor.cbSize = sizeof monitor;
    if (!hwnd || !s_window.fullscreen || s_window.exclusive || IsIconic(hwnd) ||
        !GetMonitorInfoA(MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST), &monitor) || !GetWindowRect(hwnd, &window) ||
        EqualRect(&window, &monitor.rcMonitor)) return;
    SetWindowPos(hwnd, NULL, monitor.rcMonitor.left, monitor.rcMonitor.top,
                 monitor.rcMonitor.right - monitor.rcMonitor.left, monitor.rcMonitor.bottom - monitor.rcMonitor.top,
                 SWP_NOZORDER | SWP_NOOWNERZORDER | SWP_NOACTIVATE);
    fprintf(stderr, "[WINDOW] fullscreen on another monitor or resolution, client %ux%u\n", s_window.client_w, s_window.client_h);
}

/* May the swap chain have the monitor now? */
static int window_wants_monitor(void)
{
    return s_window.mode == RSX_EXCLUSIVE && s_d3d.swap_chain && s_window.fullscreen && !s_window.exclusive && !s_window.refused &&
           GetForegroundWindow() == s_d3d.hwnd;
}
/* Take it. DXGI wants new buffers after that, so 1 when it was given. */
static int window_take_monitor(void)
{
    if (!window_wants_monitor()) return 0;
    const HRESULT hr = s_d3d.swap_chain->lpVtbl->SetFullscreenState(s_d3d.swap_chain, TRUE, NULL);
    s_window.exclusive = hr == S_OK;
    s_window.refused = !s_window.exclusive;
    fprintf(stderr, "[WINDOW] exclusive fullscreen: %s (0x%08lX)\n", s_window.exclusive ? "on" : "not now, borderless instead", (unsigned long)hr);
    return s_window.exclusive;
}
/* Give it back. The window stays as large as the monitor. */
static void window_give_monitor(void)
{
    if (!s_window.exclusive) return;
    s_window.exclusive = 0;
    s_window.stale = 1;
    const HRESULT hr = s_d3d.swap_chain->lpVtbl->SetFullscreenState(s_d3d.swap_chain, FALSE, NULL);
    fprintf(stderr, "[WINDOW] exclusive fullscreen: off (0x%08lX)\n", (unsigned long)hr);
}

static void window_set_mode(rsx_window_mode mode)
{
    if (mode != RSX_EXCLUSIVE && s_window.exclusive) {
        wait_for_gpu_required();
        window_give_monitor();
    }
    s_window.mode = mode;
    s_window.refused = 0;
    window_fullscreen(mode != RSX_WINDOWED);
}

/* Read RSX_DISPLAY_MODE and RSX_ASPECT. 0, or -1 for a value that is none. */
static int window_read_switches(rsx_window_mode* mode)
{
    s_window.fullscreen = s_window.exclusive = s_window.refused = s_window.stale = 0;   /* of an earlier window */
    s_window.client_w = s_window.client_h = s_window.picture.w = s_window.lines = s_window.own_lines = 0;
    const int given = rsx_window_mode_parse(getenv("RSX_DISPLAY_MODE"), mode);
    if (given < 0) {
        fprintf(stderr, "[D3D12] ERROR: RSX_DISPLAY_MODE takes windowed, borderless or exclusive\n");
        return -1;
    }
    const int shape = rsx_window_shape_parse(getenv("RSX_ASPECT"), &s_window.shape);
    if (shape < 0) {
        fprintf(stderr, "[D3D12] ERROR: RSX_ASPECT takes a shape from 5:4 to 4:1, such as 21:9\n");
        return -1;
    }
    if (given || shape) s_window.fit = 1;
    return 0;
}

/* Before the fitted window: its size counts the pixels of the monitor. Windows
 * would otherwise give a window on a screen of 150 % two thirds of them, and
 * stretch the picture. The function came with Windows 10. */
static void window_count_pixels(void)
{
    typedef DPI_AWARENESS_CONTEXT(WINAPI * Set)(DPI_AWARENESS_CONTEXT);
    const HMODULE user = GetModuleHandleA("user32.dll");
    const Set set = user ? (Set)(void*)GetProcAddress(user, "SetThreadDpiAwarenessContext") : NULL;
    if (set) set(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
}
/* After it: as large on the screen as a window that Windows stretches. */
static void window_first_size(rsx_window_mode mode)
{
    typedef UINT(WINAPI * Dpi)(HWND);
    const HMODULE user = GetModuleHandleA("user32.dll");
    const Dpi of_window = user ? (Dpi)(void*)GetProcAddress(user, "GetDpiForWindow") : NULL;
    const UINT dpi = of_window ? of_window(s_d3d.hwnd) : 96u;
    RECT client;
    if (GetClientRect(s_d3d.hwnd, &client)) window_sized((u32)client.right, (u32)client.bottom, 0);
    if (dpi != 96u || rsx_window_shape_other(s_window.shape, s_d3d.width, s_d3d.height)) {
        s_window.lines = s_d3d.height * (dpi ? dpi : 96u) / 96u;
        window_client();
    }
    window_set_mode(mode);
}

/* With the window messages: what the host asked for, and a fullscreen window
 * that lost its place. */
static void window_service(void)
{
    const LONG shape = InterlockedExchange(&s_window.shape_next, 0), mode = InterlockedExchange(&s_window.mode_next, 0);
    if (shape) {
        s_window.shape.w = (u32)shape >> 16;
        s_window.shape.h = (u32)shape & 0xFFFFu;
        window_client();
    }
    if (mode) window_set_mode((rsx_window_mode)(mode - 1));
    if (s_window.check) {
        s_window.check = 0;
        window_cover();
    }
}

/* 1 when the display buffers must be made again: another client, another
 * shape, or another state of the swap chain. */
static int window_moved(void)
{
    if (s_window.exclusive) {
        BOOL still = FALSE;
        if (FAILED(s_d3d.swap_chain->lpVtbl->GetFullscreenState(s_d3d.swap_chain, &still, NULL)) || !still) {
            fprintf(stderr, "[WINDOW] exclusive fullscreen: taken away\n");
            s_window.exclusive = 0;
            s_window.stale = 1;
        }
    }
    return s_window.fit && s_window.client_w && s_window.client_h &&
           (s_window.stale || window_wants_monitor() || s_window.client_w != s_window.fitted_w || s_window.client_h != s_window.fitted_h ||
            s_window.shape.w != s_window.fitted_shape.w || s_window.shape.h != s_window.fitted_shape.h);
}

/* The sizes that follow from the scale of the picture, the client of the
 * window and the shape: the display buffer, and the two scales of the draws. */
static void display_layout(void)
{
    rsx_window_rect shown = {0, 0, rsx_res_scale_px(s_d3d.res_scale, s_d3d.width), rsx_res_scale_px(s_d3d.res_scale, s_d3d.height)};
    int other = 0;   /* the picture has another shape than the title's display */
    if (s_window.fit && s_window.client_w && s_window.client_h) {
        s_window.fitted_w = s_window.client_w;
        s_window.fitted_h = s_window.client_h;
        s_window.fitted_shape = s_window.shape;
        shown = s_window.picture = rsx_window_fit(s_window.client_w, s_window.client_h, window_shape());
        other = rsx_window_shape_other(s_window.shape, s_d3d.width, s_d3d.height);
    }
    s_d3d.host_w = shown.w;
    s_d3d.host_h = shown.h;
    s_d3d.display_scale.x = rsx_res_ratio_of(shown.w, s_d3d.width);
    s_d3d.display_scale.y = rsx_res_ratio_of(shown.h, s_d3d.height);
    s_d3d.picture_scale = rsx_window_picture_scale(s_d3d.res_scale, s_d3d.width, s_d3d.height, shown, other);
    const float aspect = other ? (float)shown.w / (float)shown.h : 0.0f;
    LONG bits;
    memcpy(&bits, &aspect, sizeof bits);
    InterlockedExchange(&s_window.aspect, bits);
}
/* 1 when a part of the window is black: the picture then has buffers of its own. */
static int window_has_bars(void)
{
    return s_window.picture.w && (s_window.picture.w != s_window.fitted_w || s_window.picture.h != s_window.fitted_h);
}

/* The last step of a frame in such a window: black, and the picture into its place. */
static void window_compose(u32 fi)
{
    static const float black[4] = {0.0f, 0.0f, 0.0f, 1.0f};
    D3D12_RESOURCE_BARRIER b[2] = {0};
    D3D12_CPU_DESCRIPTOR_HANDLE view;
    if (!s_window.buffers[fi]) return;
    s_d3d.rtv_heap->lpVtbl->GetCPUDescriptorHandleForHeapStart(s_d3d.rtv_heap, &view);
    view.ptr += (SIZE_T)s_d3d.rtv_descriptor_size * (FRAME_COUNT + fi);
    for (int i = 0; i < 2; i++) b[i].Transition.Subresource = D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES;
    b[0].Transition.pResource = s_window.buffers[fi];
    b[0].Transition.StateBefore = D3D12_RESOURCE_STATE_PRESENT;
    b[0].Transition.StateAfter = D3D12_RESOURCE_STATE_RENDER_TARGET;
    s_d3d.cmd_list->lpVtbl->ResourceBarrier(s_d3d.cmd_list, 1, b);
    s_d3d.cmd_list->lpVtbl->ClearRenderTargetView(s_d3d.cmd_list, view, black, 0, NULL);
    b[0].Transition.StateBefore = D3D12_RESOURCE_STATE_RENDER_TARGET;
    b[0].Transition.StateAfter = D3D12_RESOURCE_STATE_COPY_DEST;
    b[1].Transition.pResource = s_d3d.render_targets[fi];
    b[1].Transition.StateBefore = D3D12_RESOURCE_STATE_PRESENT;
    b[1].Transition.StateAfter = D3D12_RESOURCE_STATE_COPY_SOURCE;
    s_d3d.cmd_list->lpVtbl->ResourceBarrier(s_d3d.cmd_list, 2, b);
    D3D12_TEXTURE_COPY_LOCATION to = {0}, from = {0};
    to.pResource = s_window.buffers[fi];
    from.pResource = s_d3d.render_targets[fi];
    to.Type = from.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
    s_d3d.cmd_list->lpVtbl->CopyTextureRegion(s_d3d.cmd_list, &to, s_window.picture.x, s_window.picture.y, 0, &from, NULL);
    b[0].Transition.StateBefore = D3D12_RESOURCE_STATE_COPY_DEST;
    b[0].Transition.StateAfter = D3D12_RESOURCE_STATE_PRESENT;
    b[1].Transition.StateBefore = D3D12_RESOURCE_STATE_COPY_SOURCE;
    b[1].Transition.StateAfter = D3D12_RESOURCE_STATE_PRESENT;
    s_d3d.cmd_list->lpVtbl->ResourceBarrier(s_d3d.cmd_list, 2, b);
}
