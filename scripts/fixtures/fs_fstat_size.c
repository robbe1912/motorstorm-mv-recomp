/* cellFsFstat reads the size of a file without the lock of its C runtime
 * stream. scripts/check_fs_fstat_size.py writes the production fd_alloc_file,
 * fs_seek64, fs_tell64 and fs_file_size of
 * vendor/ps3recomp/runtime/ppu/ppu_fs.cpp into fs_fstat_size.inc.
 * Usage: fixture <read-only|locked|writable|no-handle> */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#include <io.h>
#include <process.h>
#define LOCK_STREAM(f)   _lock_file(f)
#define UNLOCK_STREAM(f) _unlock_file(f)
#else
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include <pthread.h>
#define LOCK_STREAM(f)   flockfile(f)
#define UNLOCK_STREAM(f) funlockfile(f)
#endif

#define FS_MAX 8
#define FILE_SIZE 100003LL
#define HOLD_MS 1500

static FILE* g_files[FS_MAX];
static void* g_dirs[FS_MAX];
#include "fs_fstat_size.inc"

static volatile int g_held;

static double now_ms(void)
{
#ifdef _WIN32
    LARGE_INTEGER counter, frequency;
    QueryPerformanceCounter(&counter);
    QueryPerformanceFrequency(&frequency);
    return (double)counter.QuadPart * 1e3 / (double)frequency.QuadPart;
#else
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1e3 + ts.tv_nsec / 1e6;
#endif
}

static void sleep_ms(int ms)
{
#ifdef _WIN32
    Sleep((DWORD)ms);
#else
    struct timespec ts;
    ts.tv_sec = ms / 1000;
    ts.tv_nsec = (long)(ms % 1000) * 1000000L;
    nanosleep(&ts, 0);
#endif
}

/* Holds the lock of the stream for HOLD_MS, as a read in flight does. */
#ifdef _WIN32
static unsigned __stdcall holder(void* stream)
#else
static void* holder(void* stream)
#endif
{
    FILE* f = (FILE*)stream;
    LOCK_STREAM(f);
    g_held = 1;
    sleep_ms(HOLD_MS);
    g_held = 0;
    UNLOCK_STREAM(f);
#ifdef _WIN32
    return 0;
#else
    return 0;
#endif
}

static void start_holder(FILE* f)
{
#ifdef _WIN32
    if (!_beginthreadex(0, 0, holder, f, 0, 0)) { puts("FAIL thread"); exit(1); }
#else
    pthread_t thread;
    if (pthread_create(&thread, 0, holder, f)) { puts("FAIL thread"); exit(1); }
    pthread_detach(thread);
#endif
    while (!g_held) sleep_ms(1);
}

static int open_read(void)
{
    FILE* f = fopen("fs_fstat_size.tmp", "rb");
    if (!f) { puts("FAIL open"); exit(1); }
    int fd = fd_alloc_file(f, "rb");
    if (fd < 3 || fd >= FS_MAX || g_files[fd] != f) { printf("FAIL fd %d\n", fd); exit(1); }
    return fd;
}

static int same(long long got, long long want, const char* what)
{
    if (got == want) return 1;
    printf("FAIL %s: got %lld, want %lld\n", what, got, want);
    return 0;
}

int main(int argc, char** argv)
{
    const char* mode = argc > 1 ? argv[1] : "";
    FILE* f = fopen("fs_fstat_size.tmp", "wb");
    int ok;
    long long size = 0;
    if (!f) { puts("FAIL create"); return 1; }
    for (long long i = 0; i < FILE_SIZE; i++) fputc((int)(i * 7 + 3), f);
    fclose(f);

    if (!strcmp(mode, "read-only")) {
        int fd = open_read();
        fseek(g_files[fd], 12345, SEEK_SET);
        size = fs_file_size(fd);
        ok = same(size, FILE_SIZE, "size") & same(fs_tell64(g_files[fd]), 12345, "position");
        printf("%s mode=read-only size=%lld\n", ok ? "PASS" : "FAIL", size);
    } else if (!strcmp(mode, "locked")) {
        /* 2000 size calls while another thread holds the lock of the stream.
         * The proof is that the calls end while the lock is still held. The
         * time bound is coarse: the seek path waits for the full hold. */
        int fd = open_read();
        double begin, ms;
        int held;
        start_holder(g_files[fd]);
        begin = now_ms();
        for (int i = 0; i < 2000; i++) size = fs_file_size(fd);
        ms = now_ms() - begin;
        held = g_held;
        ok = same(size, FILE_SIZE, "size") & same(held, 1, "held-after-calls") & same(ms < 1000.0, 1, "fast");
        printf("%s mode=locked calls=2000 ms=%.1f held=%d\n", ok ? "PASS" : "FAIL", ms, held);
    } else if (!strcmp(mode, "writable")) {
        /* The stream can write. Its size comes from the seek path, which
         * writes out the data that the stream still holds. */
        FILE* w = fopen("fs_fstat_size.tmp", "wb");
        int fd;
        for (int i = 0; i < 1000; i++) fputc(i & 0xFF, w);
        fd = fd_alloc_file(w, "wb");
        size = fs_file_size(fd);
        ok = same(size, 1000, "size") & same(fs_tell64(w), 1000, "position");
        printf("%s mode=writable size=%lld\n", ok ? "PASS" : "FAIL", size);
    } else if (!strcmp(mode, "no-handle")) {
        /* A host that gives no size through the handle: the seek path. */
        int fd = open_read();
        fseek(g_files[fd], 777, SEEK_SET);
        g_fd_handle[fd] = -1;
        size = fs_file_size(fd);
        ok = same(size, FILE_SIZE, "size") & same(fs_tell64(g_files[fd]), 777, "position");
        printf("%s mode=no-handle size=%lld\n", ok ? "PASS" : "FAIL", size);
    } else {
        printf("FAIL unknown mode %s\n", mode);
        return 1;
    }
    remove("fs_fstat_size.tmp");
    return ok ? 0 : 1;
}
