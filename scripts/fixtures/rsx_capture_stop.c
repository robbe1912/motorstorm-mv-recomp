/* Game-free checks of the stop marker in the capture producer block.
 * The checker writes the actual block of the D3D12 backend to
 * rsx_capture_block.inc. One scenario runs per process. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <errno.h>
#include <sys/stat.h>
typedef unsigned long DWORD;
#define INVALID_FILE_ATTRIBUTES ((DWORD)-1)
#define FILE_ATTRIBUTE_DIRECTORY 0x10u
#define ERROR_FILE_NOT_FOUND 2L
#define ERROR_PATH_NOT_FOUND 3L
static DWORD last_error;
static DWORD GetLastError(void) { return last_error; }
#endif
#include "rsx_capture_schedule.h"
#include "rsx_capture_event.h"
typedef uint32_t u32;
#define CHECK(c) do { if (!(c)) { fprintf(stderr,"FAIL line %d: %s\n",__LINE__,#c); return 1; } } while (0)

/* Producer state that the block reads. */
static struct { unsigned long long frame_count; } s_d3d;
static u32 fi, s_dbg_last_draws;
static int s_present_this_frame;

/* Environment names that the block reads. An unset name returns NULL. */
static const char *env_cap, *env_arm, *env_burst, *env_stop;
static const char* rsx_env_once(const char* name)
{
    if (!strcmp(name, "RSX_CAP")) return env_cap;
    if (!strcmp(name, "RSX_CAP_ARM_FILE")) return env_arm;
    if (!strcmp(name, "RSX_CAP_BURST")) return env_burst;
    if (!strcmp(name, "RSX_CAP_STOP")) return env_stop;
    if (!strcmp(name, "RSX_CAP_SCREEN_ONLY") || !strcmp(name, "RSX_CAP_BACKBUFFER_ONLY")) return "1";
    return NULL;
}

/* Every capture that the block requests. */
static unsigned captures;
static unsigned long long captured_at[64];
static unsigned captured_reason[64];
static int captured_backbuffer[64];
static void rsx_capture_frame(u32 frame_index, u32 ndraws, u32 capidx, unsigned reason, int presenting,
                              int backbuffer_only)
{
    (void)frame_index; (void)ndraws; (void)capidx; (void)presenting;
    if (captures < 64) {
        captured_at[captures] = s_d3d.frame_count;
        captured_reason[captures] = reason;
        captured_backbuffer[captures] = backbuffer_only;
    }
    ++captures;
}

/* The file query of the block. It counts each read of the stop marker. */
static char arm_path[64] = "arm.marker", stop_path[64] = "capture.stop";
static unsigned stop_tests;
static DWORD fixture_attributes(const char* path)
{
    DWORD attributes;
    if (!strcmp(path, stop_path)) ++stop_tests;
#ifdef _WIN32
    attributes = GetFileAttributesA(path);
#else
    struct stat st;
    attributes = stat(path, &st) ? INVALID_FILE_ATTRIBUTES
        : S_ISDIR(st.st_mode) ? FILE_ATTRIBUTE_DIRECTORY : 0x80u;
    last_error = errno == ENOTDIR ? ERROR_PATH_NOT_FOUND : ERROR_FILE_NOT_FOUND;
#endif
    return attributes;
}
#define GetFileAttributesA fixture_attributes

/* One inclusion is one process of the actual block, with its own state. */
static void periodic_producer(void)
{
#include "rsx_capture_block.inc"
}
static void burst_producer(void)
{
#include "rsx_capture_block.inc"
}
static void unconfigured_producer(void)
{
#include "rsx_capture_block.inc"
}

static int create_marker(const char* path)
{
    FILE* file = fopen(path, "w");
    if (!file) return 0;
    return fclose(file) == 0;
}

/* Scheduled captures every 10 frames. Odd frames present nothing, so the due
 * sample waits for the next presented frame. The marker appears after 16
 * captures. The next due frame reads it, and no frame reads it again. */
static int periodic(void)
{
    env_cap = "1:1000:10";
    env_stop = stop_path;
    s_dbg_last_draws = 1;
    for (unsigned long long frame = 1; frame <= 400; ++frame) {
        s_d3d.frame_count = frame;
        s_present_this_frame = (frame & 1) == 0;
        if (frame == 153) CHECK(create_marker(stop_path));
        periodic_producer();
    }
    CHECK(captures == 16);
    for (unsigned k = 0; k < captures; ++k)
        CHECK(captured_at[k] == 2 + 10 * k && captured_reason[k] == RSX_CAPTURE_SCHEDULED &&
            captured_backbuffer[k]);
    CHECK(stop_tests == 17);
    printf("PASS: captures=%u stop_tests=%u\n", captures, stop_tests);
    return 0;
}

/* The marker exists before the first due capture. A later arm marker is the
 * job capture after a replay result. Its burst still runs. */
static int burst(void)
{
    env_cap = "1:1:1";
    env_arm = arm_path;
    env_burst = "3";
    env_stop = stop_path;
    s_dbg_last_draws = 1;
    CHECK(create_marker(stop_path));
    for (unsigned long long frame = 1; frame <= 60; ++frame) {
        s_d3d.frame_count = frame;
        s_present_this_frame = (frame & 1) == 0;
        if (frame == 19) CHECK(create_marker(arm_path));
        burst_producer();
    }
    CHECK(captures == 3);
    for (unsigned k = 0; k < captures; ++k)
        CHECK(captured_at[k] == 20 + 2 * k && captured_reason[k] == RSX_CAPTURE_BURST && !captured_backbuffer[k]);
    CHECK(stop_tests == 1);
    printf("PASS: captures=%u stop_tests=%u\n", captures, stop_tests);
    return 0;
}

/* Without the variable the bounded window ends at its count, as before. */
static int unconfigured(void)
{
    env_cap = "1:3:10";
    s_dbg_last_draws = 1;
    for (unsigned long long frame = 1; frame <= 100; ++frame) {
        s_d3d.frame_count = frame;
        s_present_this_frame = (frame & 1) == 0;
        unconfigured_producer();
    }
    CHECK(captures == 3);
    for (unsigned k = 0; k < captures; ++k)
        CHECK(captured_at[k] == 2 + 10 * k && captured_reason[k] == RSX_CAPTURE_SCHEDULED);
    CHECK(stop_tests == 0);
    printf("PASS: captures=%u stop_tests=%u\n", captures, stop_tests);
    return 0;
}

int main(int argc, char** argv)
{
    if (argc == 2 && !strcmp(argv[1], "periodic")) return periodic();
    if (argc == 2 && !strcmp(argv[1], "burst")) return burst();
    if (argc == 2 && !strcmp(argv[1], "unconfigured")) return unconfigured();
    fprintf(stderr, "usage: %s periodic|burst|unconfigured\n", argv[0]);
    return 2;
}
