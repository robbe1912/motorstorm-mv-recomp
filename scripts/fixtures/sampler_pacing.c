/*
 * Fixture of scripts/check_sampler_pacing.py.
 *
 * It runs the engine of the sampling profiler
 * (vendor/ps3recomp/runtime/ppu/ppu_sampler.h) with real worker threads. It
 * asserts the pacing, the flush at each report, the record format of the
 * dump, and that the dump stays off without PS3_SAMPLE_DUMP. A failed
 * assertion ends the process with exit code 1.
 * With PS3_SAMPLE_CHAIN it also asserts the chain of each line: the callers
 * of the sampled function, up to the start of the thread by the system.
 *
 * Start it with PS3_SAMPLE and PS3_SAMPLE_MAIN not set.
 *
 * Run it when other processes leave processors free. Other processes can
 * delay the sampler thread. A failure message gives their processor load.
 * Usage: sampler_pacing <output directory>
 */
#include "ppu_sampler.h"

#include <stdarg.h>

#define WORKERS     16
#define REPORT_MS   200
#define PER_MILLE   1000
#define TOLERANCE   100                 /* per mille of the expected value */

enum role { ROLE_GUEST, ROLE_HOST, ROLE_WAIT };

typedef struct worker {
    HANDLE     thread;
    DWORD      tid;
    int        role;
    uint64_t   guest_tid;               /* 0: the thread has no guest context */
    HANDLE     ready;
    volatile LONG stop;
} worker;

typedef struct record {
    uint64_t t_us, guest_tid, pc;
    uint32_t tid;
    int      kind;                      /* -1: the kind is not one of the four */
    char     name[256];
    char     chain[4096];               /* the text after ` chain=`, or empty */
    int      chain_n;                   /* names in the chain */
} record;

static worker g_worker[WORKERS];
static int    g_workers;
static HANDLE g_wake;
static unsigned g_period_us, g_expected_us, g_duration_us, g_work_us;
static LARGE_INTEGER g_frequency;
static uint64_t g_run_start;             /* start of the run on the clock of the fixture */
static uint64_t g_since_process_start;   /* start and end of the run in microseconds after the process start */
static uint64_t g_run_end_since_start;
static uint64_t g_report_at;
static int      g_report_pending;       /* a report came after the last check of the file */
static unsigned g_reports, g_flush_checks;
static unsigned g_host_busy;         /* per mille of the processor time that the other processes use */
static uint64_t g_written;              /* samples that the dump took */
static int      g_dump_on;              /* the scenario sets PS3_SAMPLE_DUMP */
static unsigned g_chain_frames;         /* callers that the scenario selects; 0: no chain */
static char     g_dump_path[PS3_SAMPLER_PATH];
static char     g_image_name[64];
static uint64_t g_image_base, g_image_end, g_ntdll_base, g_ntdll_end;
static const char* g_label;

static void fail(const char* fmt, ...)
{
    va_list ap;
    fflush(stdout);
    fputs("FAIL sampler_pacing: ", stderr);
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
    fputc('\n', stderr);
    fflush(stderr);
    exit(1);
}

#define CHECK(cond, ...) do { if (!(cond)) fail(__VA_ARGS__); } while (0)

/* ---- clock ---------------------------------------------------------------- */

static uint64_t now_us(void)
{
    LARGE_INTEGER tick;
    QueryPerformanceCounter(&tick);
    return (uint64_t)tick.QuadPart * 1000000u / (uint64_t)g_frequency.QuadPart;
}

static void spin_us(unsigned us)
{
    uint64_t end = now_us() + us;
    while (now_us() < end) {}
}

/* Microseconds from the process start to now, read through the system clock. */
static uint64_t since_process_start_us(void)
{
    FILETIME create, exit_time, kernel, user, system;
    ULARGE_INTEGER c, s;
    CHECK(GetProcessTimes(GetCurrentProcess(), &create, &exit_time, &kernel, &user),
          "GetProcessTimes");
    GetSystemTimePreciseAsFileTime(&system);
    c.LowPart = create.dwLowDateTime; c.HighPart = create.dwHighDateTime;
    s.LowPart = system.dwLowDateTime; s.HighPart = system.dwHighDateTime;
    return (s.QuadPart - c.QuadPart) / 10u;
}

/* ---- host load ------------------------------------------------------------ */

static ULARGE_INTEGER g_host_idle0, g_host_total0;   /* processor times of the host at the start of a scenario */
static ULARGE_INTEGER g_process0;                    /* processor time of this process at the start of a scenario */

static void host_time(ULARGE_INTEGER* idle, ULARGE_INTEGER* total)
{
    FILETIME idle_time, kernel, user;
    ULARGE_INTEGER k, u;
    CHECK(GetSystemTimes(&idle_time, &kernel, &user), "GetSystemTimes");
    idle->LowPart = idle_time.dwLowDateTime; idle->HighPart = idle_time.dwHighDateTime;
    k.LowPart = kernel.dwLowDateTime; k.HighPart = kernel.dwHighDateTime;
    u.LowPart = user.dwLowDateTime; u.HighPart = user.dwHighDateTime;
    total->QuadPart = k.QuadPart + u.QuadPart;
}

/* Processor time (kernel and user) of this process. */
static ULARGE_INTEGER process_time(void)
{
    FILETIME create, exit_time, kernel, user;
    ULARGE_INTEGER k, u;
    CHECK(GetProcessTimes(GetCurrentProcess(), &create, &exit_time, &kernel, &user),
          "GetProcessTimes");
    k.LowPart = kernel.dwLowDateTime; k.HighPart = kernel.dwHighDateTime;
    u.LowPart = user.dwLowDateTime; u.HighPart = user.dwHighDateTime;
    k.QuadPart += u.QuadPart;
    return k;
}

/* Per mille of the processor time of the host that the other processes used
 * in a scenario. A process at the priority of the sampler thread delays its
 * rounds. */
static unsigned host_busy_per_mille(void)
{
    ULARGE_INTEGER idle, total, busy;
    host_time(&idle, &total);
    busy.QuadPart = (total.QuadPart - g_host_total0.QuadPart)
                  - (idle.QuadPart - g_host_idle0.QuadPart);
    busy.QuadPart -= process_time().QuadPart - g_process0.QuadPart;
    return (unsigned)(busy.QuadPart * PER_MILLE / (total.QuadPart - g_host_total0.QuadPart));
}

/* ---- workers -------------------------------------------------------------- */

/* The program counter of a running worker stays in this function. */
static __declspec(noinline) void worker_spin(volatile LONG* stop)
{
    while (!*stop) {}
}

static volatile LONG g_calls_returned;  /* returns of the calls of the workers */

/* The chain of a worker holds this function. The count after the call keeps
 * each call from a tail call. */
static __declspec(noinline) DWORD WINAPI worker_proc(LPVOID p)
{
    worker* w = (worker*)p;
    if (w->role == ROLE_WAIT) {
        SetEvent(w->ready);
        WaitForSingleObject(g_wake, INFINITE);
    } else {
        SetEvent(w->ready);
        worker_spin(&w->stop);
    }
    InterlockedIncrement(&g_calls_returned);
    return 0;
}

static worker* worker_of(uint32_t tid)
{
    for (int i = 0; i < g_workers; i++)
        if (g_worker[i].tid == tid) return &g_worker[i];
    return NULL;
}

static void start_workers(int guests, int hosts, int waits)
{
    /* Three kinds of thread: a guest thread in lifted code, a host thread
     * with or without a guest context, and a guest thread in a wait. */
    g_workers = guests + hosts + waits;
    /* Each scenario starts with fresh workers. The stop of the last scenario
     * set the stop flags of its workers and the wake event. */
    ResetEvent(g_wake);
    for (int i = 0; i < g_workers; i++) {
        worker* w = &g_worker[i];
        w->stop = 0;
        w->role = i < guests ? ROLE_GUEST : (i < guests + hosts ? ROLE_HOST : ROLE_WAIT);
        w->guest_tid = w->role == ROLE_GUEST ? 0x100u + (uint64_t)i
                      : w->role == ROLE_HOST  ? ((i & 1) ? 0u : 0x200u + (uint64_t)i)
                      : 0x300u + (uint64_t)i;
        w->ready = CreateEventA(NULL, TRUE, FALSE, NULL);
        CHECK(w->ready != NULL, "CreateEventA");
        w->thread = CreateThread(NULL, 0, worker_proc, w, 0, &w->tid);
        CHECK(w->thread != NULL, "CreateThread");
        /* The workers run below the sampler: a busy worker never delays the
         * sampler thread. */
        CHECK(SetThreadPriority(w->thread, THREAD_PRIORITY_BELOW_NORMAL), "SetThreadPriority");
    }
    for (int i = 0; i < g_workers; i++)
        CHECK(WaitForSingleObject(g_worker[i].ready, 5000) == WAIT_OBJECT_0,
              "%s: worker %d does not start", g_label, i);
    /* A worker in a wait must reach its system call before the first round. */
    Sleep(20);
}

static void stop_workers(void)
{
    SetEvent(g_wake);
    for (int i = 0; i < g_workers; i++) {
        InterlockedExchange(&g_worker[i].stop, 1);
        CHECK(WaitForSingleObject(g_worker[i].thread, 5000) == WAIT_OBJECT_0,
              "%s: worker %d does not stop", g_label, i);
        CloseHandle(g_worker[i].thread);
        CloseHandle(g_worker[i].ready);
    }
}

/* Lines in the dump: the number of line feeds, read through one handle
 * that stays open for the scenario. The count is what the disk holds next
 * to the file that the sampler holds open for writing. Each new open of
 * the file costs 10 to 80 ms on a host with an antivirus that scans every
 * open, and that time lands in a round. */
static HANDLE g_dump_read = INVALID_HANDLE_VALUE;

static uint64_t file_lines(void)
{
    unsigned char block[65536];
    DWORD got;
    uint64_t lines = 0;
    CHECK(SetFilePointer(g_dump_read, 0, NULL, FILE_BEGIN) != INVALID_SET_FILE_POINTER,
          "%s: SetFilePointer on the dump file", g_label);
    while (ReadFile(g_dump_read, block, sizeof block, &got, NULL) && got)
        for (DWORD i = 0; i < got; i++) lines += block[i] == '\n';
    return lines;
}

/* ---- hooks of the fixture ------------------------------------------------- */

static void fixture_begin(void* user)
{
    (void)user;
}

static int fixture_select(void* user, uint32_t tid)
{
    (void)user;
    return worker_of(tid) != NULL;
}

static void fixture_suspended(void* user, uint32_t tid, const CONTEXT* context)
{
    (void)user; (void)tid; (void)context;
}

/* One sample takes work, as the table updates of the game do. */
static void fixture_count(void* user, uint32_t tid, const CONTEXT* context)
{
    (void)user; (void)tid; (void)context;
    g_written++;
    spin_us(g_work_us);
}

static uint64_t fixture_guest_tid(void* user, uint32_t tid)
{
    const worker* w = worker_of(tid);
    (void)user;
    return w ? w->guest_tid : 0;
}

/* A worker of ROLE_GUEST is lifted guest code, whatever its program counter
 * is: the fixture has no lifted code. The name is the guest function. */
static int fixture_guest(void* user, uint32_t tid, uint64_t pc, char* name, size_t cap)
{
    const worker* w = worker_of(tid);
    (void)user; (void)pc;
    if (!w || w->role != ROLE_GUEST) return 0;
    snprintf(name, cap, "func_%08llX", (unsigned long long)(0x10000u + w->guest_tid * 0x10u));
    return 1;
}

static int fixture_report_due(void* user)
{
    (void)user;
    return now_us() >= g_report_at;
}

static void fixture_report(void* user)
{
    (void)user;
    g_reports++;
    g_report_pending = g_dump_on;
    g_report_at = now_us() + REPORT_MS * 1000u;
}

/* The stop check runs after the flush of a report: each line written is on
 * the disk at that point. */
static int fixture_stop(void* user)
{
    (void)user;
    if (g_report_pending) {
        uint64_t on_disk;
        g_report_pending = 0;
        g_flush_checks++;
        on_disk = file_lines();
        CHECK(on_disk == g_written, "%s: %llu lines written, %llu on disk after a report",
              g_label, (unsigned long long)g_written, (unsigned long long)on_disk);
    }
    return now_us() - g_run_start >= g_duration_us;
}

/* ---- the dump file -------------------------------------------------------- */

static int directory_entries(const char* dir)
{
    char pattern[1024];
    WIN32_FIND_DATAA fd;
    snprintf(pattern, sizeof pattern, "%s/*", dir);
    HANDLE find = FindFirstFileA(pattern, &fd);
    int n = 0;
    CHECK(find != INVALID_HANDLE_VALUE, "%s: the directory %s is not open", g_label, dir);
    do {
        if (strcmp(fd.cFileName, ".") != 0 && strcmp(fd.cFileName, "..") != 0) n++;
    } while (FindNextFileA(find, &fd));
    FindClose(find);
    return n;
}

static int take_text(const char** p, const char* text)
{
    size_t n = strlen(text);
    if (strncmp(*p, text, n) != 0) return 0;
    *p += n;
    return 1;
}

/* Decimal digits: one or more. */
static int take_decimal(const char** p, uint64_t* value)
{
    const char* s = *p;
    if (*s < '0' || *s > '9') return 0;
    for (*value = 0; *s >= '0' && *s <= '9'; s++) *value = *value * 10u + (uint64_t)(*s - '0');
    *p = s;
    return 1;
}

/* Upper-case hexadecimal digits: exactly `count`. */
static int take_hex(const char** p, int count, uint64_t* value)
{
    const char* s = *p;
    *value = 0;
    for (int i = 0; i < count; i++, s++) {
        int d = *s >= '0' && *s <= '9' ? *s - '0'
              : *s >= 'A' && *s <= 'F' ? *s - 'A' + 10 : -1;
        if (d < 0) return 0;
        *value = *value * 16u + (uint64_t)d;
    }
    *p = s;
    return 1;
}

static const char* kind_name(int kind)
{
    static const char* const names[] = { "guest", "host", "ntdll", "other" };
    return kind >= 0 && kind < 4 ? names[kind] : "?";
}

/* One line in the exact format of the dump:
 * t_us=<digits> tid=<digits> gt=<digits> pc=0x<16 upper-case hex digits>
 * kind=<guest|host|ntdll|other> name=<name: not empty, without a space>
 * then, when the scenario selects a chain, ` chain=<name>|<name>|...`. */
static int take_record(const char* p, record* r)
{
    uint64_t tid;
    const char* rest;
    static const char* const names[] = { "guest", "host", "ntdll", "other" };
    r->kind = -1;
    r->chain[0] = '\0';
    r->chain_n = 0;
    if (!take_text(&p, "t_us=") || !take_decimal(&p, &r->t_us)) return 0;
    if (!take_text(&p, " tid=") || !take_decimal(&p, &tid) || tid > 0xFFFFFFFFu) return 0;
    r->tid = (uint32_t)tid;
    if (!take_text(&p, " gt=") || !take_decimal(&p, &r->guest_tid)) return 0;
    if (!take_text(&p, " pc=0x") || !take_hex(&p, 16, &r->pc)) return 0;
    if (!take_text(&p, " kind=")) return 0;
    for (int k = 0; k < 4; k++) {
        size_t n = strlen(names[k]);
        if (strncmp(p, names[k], n) == 0 && strncmp(p + n, " name=", 6) == 0) {
            r->kind = k;
            p += n + 6;
        }
    }
    if (r->kind < 0) return 0;
    /* The name ends at the first space. The rest is the chain. */
    rest = strchr(p, ' ');
    {
        size_t length = rest ? (size_t)(rest - p) : strlen(p);
        if (!length || length >= sizeof r->name) return 0;
        memcpy(r->name, p, length);
        r->name[length] = '\0';
    }
    if (rest) {
        rest++;
        if (!take_text(&rest, "chain=") || !*rest || strchr(rest, ' ') ||
            strlen(rest) >= sizeof r->chain)
            return 0;
        strcpy(r->chain, rest);
        r->chain_n++;
        for (const char* s = rest; *s; s++)
            if (*s == '|') r->chain_n++;
    }
    return strchr(r->name, '\r') == NULL && strchr(r->chain, '\r') == NULL;
}

/* Bytes of one name of a chain in chain_entries. */
#define CHAIN_NAME 160

/* The names of a chain apart by `|`, at most max. Returns the count, or -1
 * when a name is empty or longer than CHAIN_NAME bytes. */
static int chain_entries(const char* chain, char names[][CHAIN_NAME], int max)
{
    int n = 0;
    while (*chain && n < max) {
        const char* bar = strchr(chain, '|');
        size_t length = bar ? (size_t)(bar - chain) : strlen(chain);
        if (!length || length >= CHAIN_NAME) return -1;
        memcpy(names[n], chain, length);
        names[n][length] = '\0';
        n++;
        chain += length;
        if (bar) chain++;
    }
    return *chain ? -1 : n;
}

/* 1 when one name of the chain is the module `module` with an offset. */
static int chain_has_module(char names[][CHAIN_NAME], int n, const char* module)
{
    char prefix[96];
    snprintf(prefix, sizeof prefix, "%s+0x", module);
    for (int i = 0; i < n; i++)
        if (strncmp(names[i], prefix, strlen(prefix)) == 0) return 1;
    return 0;
}

/* 1 when one name of the chain is the fixture image with an offset inside
 * the function that holds `function`. */
static int chain_has_function(char names[][CHAIN_NAME], int n, uint64_t function)
{
    DWORD64 base = 0;
    PRUNTIME_FUNCTION range = RtlLookupFunctionEntry(function, &base, NULL);
    char prefix[96];
    size_t length;
    CHECK(range != NULL, "%s: the function at 0x%llX has no unwind information",
          g_label, (unsigned long long)function);
    snprintf(prefix, sizeof prefix, "%s+0x", g_image_name);
    length = strlen(prefix);
    for (int i = 0; i < n; i++) {
        const char* digits = names[i] + length;
        uint64_t rva;
        if (strlen(names[i]) != length + 8 || strncmp(names[i], prefix, length) != 0 ||
            !take_hex(&digits, 8, &rva))
            continue;
        if (rva >= range->BeginAddress && rva < range->EndAddress) return 1;
    }
    return 0;
}

static void check_record(const worker* w, const record* r, unsigned line)
{
    char name[96];
    char names[PS3_SAMPLER_CHAIN][CHAIN_NAME];
    int n, i;
    CHECK(r->guest_tid == w->guest_tid,
          "%s: line %u: gt=%llu, the guest thread id of host thread %lu is %llu",
          g_label, line, (unsigned long long)r->guest_tid, (unsigned long)w->tid,
          (unsigned long long)w->guest_tid);
    if (w->role == ROLE_GUEST) {
        CHECK(r->pc >= g_image_base && r->pc < g_image_end,
              "%s: line %u: a guest thread runs at 0x%llX, outside the fixture image",
              g_label, line, (unsigned long long)r->pc);
        snprintf(name, sizeof name, "func_%08llX",
                 (unsigned long long)(0x10000u + w->guest_tid * 0x10u));
        CHECK(r->kind == 0 && strcmp(r->name, name) == 0,
              "%s: line %u: kind %s name %s, expected guest %s",
              g_label, line, kind_name(r->kind), r->name, name);
    } else if (w->role == ROLE_HOST) {
        CHECK(r->pc >= g_image_base && r->pc < g_image_end,
              "%s: line %u: a host thread runs at 0x%llX, outside the fixture image",
              g_label, line, (unsigned long long)r->pc);
        snprintf(name, sizeof name, "%s+0x%08llX", g_image_name,
                 (unsigned long long)((r->pc - g_image_base) & ~(uint64_t)15));
        CHECK(r->kind == 1 && strcmp(r->name, name) == 0,
              "%s: line %u: kind %s name %s, expected host %s",
              g_label, line, kind_name(r->kind), r->name, name);
    } else {
        CHECK(r->pc >= g_ntdll_base && r->pc < g_ntdll_end,
              "%s: line %u: a waiting thread is at 0x%llX, outside ntdll.dll",
              g_label, line, (unsigned long long)r->pc);
        snprintf(name, sizeof name, "ntdll.dll+0x%08llX",
                 (unsigned long long)((r->pc - g_ntdll_base) & ~(uint64_t)15));
        CHECK(r->kind == 2 && strcmp(r->name, name) == 0,
              "%s: line %u: kind %s name %s, expected ntdll %s",
              g_label, line, kind_name(r->kind), r->name, name);
    }
    if (!g_chain_frames) {
        CHECK(r->chain_n == 0, "%s: line %u has a chain and PS3_SAMPLE_CHAIN is not set: %s",
              g_label, line, r->chain);
        return;
    }
    CHECK(r->chain_n > 0, "%s: line %u has no chain", g_label, line);
    n = chain_entries(r->chain, names, PS3_SAMPLER_CHAIN);
    CHECK(n == r->chain_n, "%s: line %u: %d names in the chain %s", g_label, line, n, r->chain);
    if (w->role == ROLE_GUEST) {
        /* The fixture names each address of a guest thread with its guest function. */
        for (i = 0; i < n; i++)
            CHECK(strcmp(names[i], name) == 0,
                  "%s: line %u: caller %d is %s, the thread is guest code %s",
                  g_label, line, i, names[i], name);
    } else {
        /* The system starts the thread in worker_proc. worker_spin returns
         * into worker_proc: its caller is the first name of the chain. */
        if (w->role == ROLE_HOST) {
            CHECK(n >= 3, "%s: line %u: a host thread has %d callers: %s",
                  g_label, line, n, r->chain);
            CHECK(chain_has_function(names, 1, (uint64_t)worker_proc),
                  "%s: line %u: the caller of worker_spin is %s, expected an offset in worker_proc",
                  g_label, line, names[0]);
        } else {
            CHECK(chain_has_function(names, n, (uint64_t)worker_proc),
                  "%s: line %u: the chain of a waiting thread holds no worker_proc: %s",
                  g_label, line, r->chain);
        }
        CHECK(chain_has_module(names, n, "ntdll.dll"),
              "%s: line %u: the chain holds no ntdll.dll: %s", g_label, line, r->chain);
    }
}

/* Every line is a record of one worker, each round holds each worker once,
 * the rounds keep the interval, and the clock of the dump is the clock of
 * the process. */
static void check_dump(void)
{
    FILE* f = fopen(g_dump_path, "rb");
    long size;
    unsigned char* data;
    char* s;
    unsigned lines = 0, rounds = 0, in_round = 0;
    uint32_t seen[WORKERS];
    uint64_t round_t = 0, first_t = 0, last_t = 0, interval_sum = 0;
    uint64_t mean, window, expected_rounds;
    CHECK(f != NULL, "%s: the dump file %s is not open", g_label, g_dump_path);
    CHECK(fseek(f, 0, SEEK_END) == 0, "fseek");
    size = ftell(f);
    CHECK(size > 0, "%s: the dump file is empty", g_label);
    data = (unsigned char*)malloc((size_t)size + 1);
    CHECK(data != NULL, "malloc");
    rewind(f);
    CHECK(fread(data, 1, (size_t)size, f) == (size_t)size, "fread");
    fclose(f);
    data[size] = 0;
    s = (char*)data;
    while (*s) {
        record r;
        worker* w;
        char* e = strchr(s, '\n');
        *e = 0;
        lines++;
        CHECK(take_record(s, &r), "%s: line %u is not a record: %s", g_label, lines, s);
        w = worker_of(r.tid);
        CHECK(w != NULL, "%s: line %u: host thread %lu is not a worker", g_label, lines,
              (unsigned long)r.tid);
        check_record(w, &r, lines);
        /* The lines of one round hold one time. */
        if (lines == 1 || r.t_us != round_t) {
            if (lines > 1)
                CHECK(in_round == (unsigned)g_workers,
                      "%s: the round at t_us=%llu holds %u lines, %d workers",
                      g_label, (unsigned long long)round_t, in_round, g_workers);
            if (rounds > 0) {
                uint64_t interval = r.t_us - round_t;
                CHECK(interval > 0, "%s: t_us goes back from %llu to %llu", g_label,
                      (unsigned long long)round_t, (unsigned long long)r.t_us);
                interval_sum += interval;
            }
            rounds++;
            round_t = r.t_us;
            in_round = 0;
            if (rounds == 1) first_t = r.t_us;
        }
        for (unsigned j = 0; j < in_round; j++)
            CHECK(seen[j] != r.tid, "%s: host thread %lu is twice in the round at t_us=%llu",
                  g_label, (unsigned long)r.tid, (unsigned long long)round_t);
        seen[in_round++] = r.tid;
        last_t = r.t_us;
        s = e + 1;
    }
    CHECK(in_round == (unsigned)g_workers, "%s: the last round holds %u lines, %d workers",
          g_label, in_round, g_workers);
    free(data);
    /* Line count. */
    CHECK(lines == g_written, "%s: %llu lines written, %u in the file", g_label,
          (unsigned long long)g_written, lines);
    CHECK(g_reports >= 2 && g_flush_checks >= 2, "%s: %u reports, %u flush checks", g_label,
          g_reports, g_flush_checks);
    CHECK(rounds >= 2, "%s: %u rounds", g_label, rounds);
    /* The interval holds within the tolerance. */
    mean = interval_sum / (rounds - 1);
    CHECK(mean * PER_MILLE >= (uint64_t)g_expected_us * (PER_MILLE - TOLERANCE) &&
          mean * PER_MILLE <= (uint64_t)g_expected_us * (PER_MILLE + TOLERANCE),
          "%s: mean interval %llu us, expected %u us; the host is %u per mille busy", g_label,
          (unsigned long long)mean, g_expected_us, g_host_busy);
    /* Line count against the duration: one round per interval. */
    window = g_run_end_since_start - g_since_process_start;
    expected_rounds = window / g_expected_us + 1;
    CHECK(rounds * PER_MILLE >= expected_rounds * (PER_MILLE - TOLERANCE) &&
          rounds * PER_MILLE <= (expected_rounds + 2) * (PER_MILLE + TOLERANCE),
          "%s: %u rounds in %llu us, expected %llu", g_label, rounds,
          (unsigned long long)window, (unsigned long long)expected_rounds);
    /* t_us counts microseconds since the process start. */
    CHECK(first_t + 200000u >= g_since_process_start && first_t <= g_since_process_start + 200000u,
          "%s: the first round is at t_us=%llu, %llu us after the process start", g_label,
          (unsigned long long)first_t, (unsigned long long)g_since_process_start);
    CHECK((last_t - first_t) * PER_MILLE >= window * (PER_MILLE - TOLERANCE) &&
          (last_t - first_t) * PER_MILLE <= window * (PER_MILLE + TOLERANCE),
          "%s: the dump spans %llu us, the run spans %llu us", g_label,
          (unsigned long long)(last_t - first_t), (unsigned long long)window);
    printf("PASS %s: period %u us, %d threads, %u rounds, mean interval %llu us, "
           "%u lines, %u reports\n", g_label, g_period_us, g_workers, rounds,
           (unsigned long long)mean, lines, g_reports);
}

/* ---- scenarios ------------------------------------------------------------ */

static void run_scenario(const char* label, const char* out_dir, unsigned period_ms,
                         int guests, int hosts, int waits, unsigned work_us,
                         unsigned expected_us, unsigned duration_ms, int dump_on,
                         unsigned chain_frames)
{
    char period[16], chain[16];
    ps3_sampler_config config;
    ps3_sampler_hooks hooks;
    memset(&hooks, 0, sizeof hooks);
    g_label = label;
    g_period_us = period_ms * 1000u;
    g_expected_us = expected_us;
    g_duration_us = duration_ms * 1000u;
    g_work_us = work_us;
    g_reports = g_flush_checks = 0;
    g_report_pending = 0;
    g_written = 0;
    g_dump_on = dump_on;
    snprintf(period, sizeof period, "%u", period_ms);
    snprintf(g_dump_path, sizeof g_dump_path, "%s/dump-%s.txt", out_dir, label);
    _putenv_s("PS3_SAMPLE", period);
    /* An empty path keeps the dump off, as a variable that is not set. */
    _putenv_s("PS3_SAMPLE_DUMP", dump_on ? g_dump_path : "");
    g_chain_frames = chain_frames;
    /* An empty value keeps the chain off, as a variable that is not set. */
    snprintf(chain, sizeof chain, "%u", chain_frames);
    _putenv_s("PS3_SAMPLE_CHAIN", chain_frames ? chain : "");
    DeleteFileA(g_dump_path);
    if (dump_on) {
        /* The engine truncates the file when it opens it. */
        g_dump_read = CreateFileA(g_dump_path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL,
                                  OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL | FILE_FLAG_SEQUENTIAL_SCAN, NULL);
        CHECK(g_dump_read != INVALID_HANDLE_VALUE, "%s: the dump file %s does not open for a read",
              label, g_dump_path);
    }
    CHECK(ps3_sampler_config_load(&config), "%s: PS3_SAMPLE is set", label);
    CHECK(config.period_us == g_period_us, "%s: period %u us, expected %u us", label,
          config.period_us, g_period_us);
    CHECK((config.dump_path[0] != 0) == (dump_on != 0),
          "%s: the dump path is %s, the dump is %s", label,
          config.dump_path[0] ? config.dump_path : "empty", dump_on ? "on" : "off");
    CHECK(config.chain_frames == g_chain_frames,
          "%s: PS3_SAMPLE_CHAIN gives %u frames, expected %u", label, config.chain_frames,
          g_chain_frames);
    host_time(&g_host_idle0, &g_host_total0);
    g_process0 = process_time();
    start_workers(guests, hosts, waits);
    hooks.user       = NULL;
    hooks.begin      = fixture_begin;
    hooks.select     = fixture_select;
    hooks.suspended  = fixture_suspended;
    hooks.count      = fixture_count;
    hooks.report_due = fixture_report_due;
    hooks.report     = fixture_report;
    hooks.stop       = fixture_stop;
    hooks.guest_tid  = fixture_guest_tid;
    hooks.guest      = fixture_guest;
    g_report_at = now_us() + REPORT_MS * 1000u;
    g_run_start = now_us();
    g_since_process_start = since_process_start_us();
    ps3_sampler_run(&config, &hooks);
    g_run_end_since_start = since_process_start_us();
    g_host_busy = host_busy_per_mille();
    stop_workers();
    if (dump_on) check_dump();
    else {
        CHECK(g_written >= g_duration_us / g_expected_us / 2,
              "%s: %llu samples without the dump", label, (unsigned long long)g_written);
        CHECK(directory_entries(".") == 0,
              "%s: PS3_SAMPLE_DUMP is not set and the working directory holds a file", label);
        printf("PASS %s: period %u us, %d threads, %llu samples, no dump file\n", label,
               g_period_us, g_workers, (unsigned long long)g_written);
    }
    if (g_dump_read != INVALID_HANDLE_VALUE) {
        CloseHandle(g_dump_read);
        g_dump_read = INVALID_HANDLE_VALUE;
    }
}

static uint64_t module_end(uint64_t base)
{
    const IMAGE_DOS_HEADER* dos = (const IMAGE_DOS_HEADER*)base;
    const IMAGE_NT_HEADERS* nt = (const IMAGE_NT_HEADERS*)(base + (uint64_t)dos->e_lfanew);
    return base + nt->OptionalHeader.SizeOfImage;
}

static void check_config(void)
{
    ps3_sampler_config config;
    /* PS3_SAMPLE is not set at the start of the process. */
    CHECK(!ps3_sampler_config_load(&config), "the profiler is on without PS3_SAMPLE");
    _putenv_s("PS3_SAMPLE", "abc");
    CHECK(ps3_sampler_config_load(&config) && config.period_us == 5000u,
          "PS3_SAMPLE=abc gives %u us", config.period_us);
    _putenv_s("PS3_SAMPLE", "0");
    CHECK(ps3_sampler_config_load(&config) && config.period_us == 5000u,
          "PS3_SAMPLE=0 gives %u us", config.period_us);
    _putenv_s("PS3_SAMPLE", "20");
    CHECK(ps3_sampler_config_load(&config) && config.period_us == 20000u && !config.main_only,
          "PS3_SAMPLE=20 gives %u us", config.period_us);
    _putenv_s("PS3_SAMPLE_MAIN", "1");
    CHECK(ps3_sampler_config_load(&config) && config.main_only, "PS3_SAMPLE_MAIN is off");
    _putenv_s("PS3_SAMPLE_MAIN", "");
    _putenv_s("PS3_SAMPLE_CHAIN", "abc");
    CHECK(ps3_sampler_config_load(&config) && config.chain_frames == 0,
          "PS3_SAMPLE_CHAIN=abc gives %u frames", config.chain_frames);
    _putenv_s("PS3_SAMPLE_CHAIN", "999");
    CHECK(ps3_sampler_config_load(&config) && config.chain_frames == PS3_SAMPLER_CHAIN,
          "PS3_SAMPLE_CHAIN=999 gives %u frames, the limit is %u", config.chain_frames,
          (unsigned)PS3_SAMPLER_CHAIN);
    _putenv_s("PS3_SAMPLE_CHAIN", "");
    printf("PASS config: off without PS3_SAMPLE, period, main flag and chain\n");
}

int main(int argc, char** argv)
{
    char cwd[1024], image[1024], nodump[1024];
    const char* base;
    CHECK(argc == 2, "usage: sampler_pacing <output directory>");
    QueryPerformanceFrequency(&g_frequency);
    g_wake = CreateEventA(NULL, TRUE, FALSE, NULL);
    CHECK(g_wake != NULL, "CreateEventA");
    g_image_base = (uint64_t)GetModuleHandleA(NULL);
    g_image_end = module_end(g_image_base);
    g_ntdll_base = (uint64_t)GetModuleHandleA("ntdll.dll");
    g_ntdll_end = module_end(g_ntdll_base);
    GetModuleFileNameA(NULL, image, sizeof image);
    base = strrchr(image, '\\');
    snprintf(g_image_name, sizeof g_image_name, "%s", base ? base + 1 : image);
    GetCurrentDirectoryA(sizeof cwd, cwd);
    snprintf(nodump, sizeof nodump, "%s/nodump", argv[1]);
    CHECK(CreateDirectoryA(nodump, NULL) || GetLastError() == ERROR_ALREADY_EXISTS,
          "CreateDirectoryA %s", nodump);
    check_config();
    run_scenario("one", argv[1], 1, 1, 0, 0, 200, 1000, 1000, 1, 0);
    run_scenario("all", argv[1], 5, 10, 3, 3, 50, 5000, 1000, 1, 0);
    /* PS3_SAMPLE_CHAIN adds the callers of the sampled function to each line. */
    run_scenario("chain", argv[1], 5, 4, 3, 3, 50, 5000, 1000, 1, 12);
    /* A round that ends after its due time starts at the next point of the
     * grid. The round takes 0.9 ms of work and about 0.3 ms for the sample,
     * so its end is near the next point of 1 ms and the timer fires there:
     * the mean interval is 2 ms. A pacer that adds the period to the end of
     * the round gives 2.45 ms. A pacer that lets a late round burst gives
     * 1.2 ms. */
    run_scenario("late", argv[1], 1, 1, 0, 0, 900, 2000, 500, 1, 0);
    /* Without PS3_SAMPLE_DUMP no file opens. A file that opens by error lands
     * in the working directory, which stays empty. */
    CHECK(SetCurrentDirectoryA(nodump), "SetCurrentDirectoryA %s", nodump);
    run_scenario("nodump", argv[1], 2, 1, 1, 0, 0, 2000, 300, 0, 0);
    CHECK(SetCurrentDirectoryA(cwd), "SetCurrentDirectoryA %s", cwd);
    puts("PASS sampler_pacing");
    return 0;
}
