/*
 * ps3recomp - reads the 2026 Steam Controller on Windows
 *
 * See pad_steam_controller.h for the reports and for the origin of their
 * layout (SDL, zlib licence; this file is new code after its driver).
 *
 * One thread owns the device. It waits for reports, so a poll of the guest
 * costs one lock and one copy, and the search for the device, which walks the
 * device tree, never runs on a guest thread.
 */
#include "pad_steam_controller.h"

#ifdef _WIN32

#ifndef WIN32_LEAN_AND_MEAN
  #define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <setupapi.h>
#include <hidsdi.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#pragma comment(lib, "hid.lib")
#pragma comment(lib, "setupapi.lib")

#define STEAM_VENDOR        0x28DE
#define STEAM_FIRST_PRODUCT 0x1302      /* USB; 1303 Bluetooth; 1304, 1305 pucks */
#define STEAM_LAST_PRODUCT  0x1305
#define STEAM_MAX_DEVICES   8           /* a puck has one interface per controller */
#define STEAM_REPORT_BYTES  256
#define STEAM_RESCAN_MS     3000
#define STEAM_LIZARD_MS     3000

typedef struct {
    HANDLE        file;
    OVERLAPPED    wait;
    DWORD         bytes;                /* of an input report */
    USHORT        feature_bytes;
    USHORT        product;
    unsigned char report[STEAM_REPORT_BYTES];
} SteamDevice;

static SRWLOCK       s_lock = SRWLOCK_INIT;
static PadSteamState s_state;
static int           s_connected;
static volatile LONG s_started;

static void publish(const PadSteamState* state)
{
    static const PadSteamState neutral;
    AcquireSRWLockExclusive(&s_lock);
    s_connected = state != NULL;
    s_state = state ? *state : neutral;
    ReleaseSRWLockExclusive(&s_lock);
}

static int in_front(void)
{
    DWORD pid = 0;
    HWND front = GetForegroundWindow();
    if (front) GetWindowThreadProcessId(front, &pid);
    return pid == GetCurrentProcessId();
}

/* Without a program that reads it the controller is a mouse and a keyboard
 * ("lizard mode"). The setting holds for a few seconds only: the controller
 * goes back on its own when the game ends or loses the focus. */
static void lizard_off(const SteamDevice* d)
{
    unsigned char message[STEAM_REPORT_BYTES] = {
        1,      /* report id */
        0x87,   /* ID_SET_SETTINGS_VALUES */
        3,      /* one setting of three bytes */
        9,      /* SETTING_LIZARD_MODE */
        0, 0    /* LIZARD_MODE_OFF */
    };
    if (d->feature_bytes >= 6 && d->feature_bytes <= sizeof message)
        HidD_SetFeature(d->file, message, d->feature_bytes);
}

static int start_read(SteamDevice* d)
{
    return ReadFile(d->file, d->report, d->bytes, NULL, &d->wait) || GetLastError() == ERROR_IO_PENDING;
}

static int open_device(const char* path, SteamDevice* d)
{
    HIDD_ATTRIBUTES about = { sizeof about, 0, 0, 0 };
    PHIDP_PREPARSED_DATA data = NULL;
    HIDP_CAPS caps;
    int ok = 0;

    memset(d, 0, sizeof *d);
    d->file = CreateFileA(path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL,
                          OPEN_EXISTING, FILE_FLAG_OVERLAPPED, NULL);
    if (d->file == INVALID_HANDLE_VALUE) return 0;      /* its mouse and its keyboard refuse */
    if (HidD_GetAttributes(d->file, &about) && about.VendorID == STEAM_VENDOR &&
        about.ProductID >= STEAM_FIRST_PRODUCT && about.ProductID <= STEAM_LAST_PRODUCT &&
        HidD_GetPreparsedData(d->file, &data)) {
        ok = HidP_GetCaps(data, &caps) == HIDP_STATUS_SUCCESS && caps.UsagePage >= 0xFF00 &&
             caps.InputReportByteLength >= PAD_STEAM_STATE_BYTES &&
             caps.InputReportByteLength <= STEAM_REPORT_BYTES;
        HidD_FreePreparsedData(data);
    }
    if (ok) {
        d->bytes = caps.InputReportByteLength;
        d->feature_bytes = caps.FeatureReportByteLength;
        d->product = about.ProductID;
        d->wait.hEvent = CreateEventA(NULL, TRUE, FALSE, NULL);
        ok = d->wait.hEvent && start_read(d);
        if (!ok && d->wait.hEvent) CloseHandle(d->wait.hEvent);
    }
    if (!ok) CloseHandle(d->file);
    return ok;
}

static unsigned open_all(SteamDevice* devices)
{
    GUID hid;
    HDEVINFO set;
    SP_DEVICE_INTERFACE_DATA entry;
    unsigned count = 0;

    HidD_GetHidGuid(&hid);
    set = SetupDiGetClassDevsA(&hid, NULL, NULL, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE);
    if (set == INVALID_HANDLE_VALUE) return 0;
    entry.cbSize = sizeof entry;
    for (DWORD i = 0; count < STEAM_MAX_DEVICES && SetupDiEnumDeviceInterfaces(set, NULL, &hid, i, &entry); i++) {
        union { SP_DEVICE_INTERFACE_DETAIL_DATA_A detail; char room[1024]; } u;
        u.detail.cbSize = sizeof u.detail;
        if (!SetupDiGetDeviceInterfaceDetailA(set, &entry, &u.detail, sizeof u, NULL, NULL)) continue;
        /* USB: vid_28de&pid_1304. Bluetooth: _dev_vid&0228de_pid&1303. Do not
         * open the devices of others. */
        _strlwr_s(u.detail.DevicePath, sizeof u - offsetof(SP_DEVICE_INTERFACE_DETAIL_DATA_A, DevicePath));
        if (!strstr(u.detail.DevicePath, "28de") || !strstr(u.detail.DevicePath, "130")) continue;
        count += (unsigned)open_device(u.detail.DevicePath, &devices[count]);
    }
    SetupDiDestroyDeviceInfoList(set);
    return count;
}

static void close_all(SteamDevice* devices, unsigned count)
{
    for (unsigned i = 0; i < count; i++) {
        DWORD bytes;
        CancelIoEx(devices[i].file, &devices[i].wait);
        GetOverlappedResult(devices[i].file, &devices[i].wait, &bytes, TRUE);   /* the buffer is ours again */
        CloseHandle(devices[i].file);
        CloseHandle(devices[i].wait.hEvent);
    }
}

/* Reads until a device fails, for example when the puck is pulled. */
static void read_devices(SteamDevice* devices, unsigned count)
{
    HANDLE events[STEAM_MAX_DEVICES];
    int active = -1;                    /* the first controller that sends is the pad */
    ULONGLONG lizard = 0;

    for (unsigned i = 0; i < count; i++) events[i] = devices[i].wait.hEvent;
    for (;;) {
        DWORD which = WaitForMultipleObjects(count, events, FALSE, INFINITE), bytes = 0;
        SteamDevice* d;
        PadSteamState state;
        int me, kind;

        if (which >= WAIT_OBJECT_0 + count) return;
        me = (int)(which - WAIT_OBJECT_0);
        d = &devices[me];
        if (!GetOverlappedResult(d->file, &d->wait, &bytes, FALSE)) return;
        kind = pad_steam_parse(d->report, bytes, &state);
        if (kind == PAD_STEAM_STATE && active < 0) {
            active = me;
            lizard = 0;
            printf("[cellPad] Steam Controller on port 0 (28DE:%04X)\n", d->product);
            fflush(stdout);
        }
        if (me == active) {
            ULONGLONG now = GetTickCount64();
            if (kind == PAD_STEAM_STATE) publish(&state);
            if (kind == PAD_STEAM_DISCONNECT) {
                active = -1;
                publish(NULL);
                printf("[cellPad] Steam Controller disconnected\n");
                fflush(stdout);
            } else if ((!lizard || now - lizard >= STEAM_LIZARD_MS) && in_front()) {
                lizard_off(d);
                lizard = now;
            }
        }
        if (!start_read(d)) return;
    }
}

static DWORD WINAPI reader(LPVOID unused)
{
    static SteamDevice devices[STEAM_MAX_DEVICES];
    (void)unused;
    for (;;) {
        unsigned count = open_all(devices);
        if (count) {
            read_devices(devices, count);
            publish(NULL);
            close_all(devices, count);
        }
        Sleep(STEAM_RESCAN_MS);
    }
}

void pad_steam_start(void)
{
    const char* text = getenv("PAD_STEAM_CONTROLLER");
    HANDLE thread;
    if (text && !strcmp(text, "0")) return;
    if (InterlockedExchange(&s_started, 1)) return;
    thread = CreateThread(NULL, 0, reader, NULL, 0, NULL);
    if (thread) CloseHandle(thread);
}

int pad_steam_read(PadSteamState* out)
{
    int connected;
    AcquireSRWLockShared(&s_lock);
    connected = s_connected;
    *out = s_state;
    ReleaseSRWLockShared(&s_lock);
    return connected;
}

#else

void pad_steam_start(void) {}
int pad_steam_read(PadSteamState* out) { (void)out; return 0; }

#endif
