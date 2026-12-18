/*
 * MS_MAIN_SPLIT: the time of the sections of the race frame on the main thread
 * (issue 333, the frame budget of the Deck).
 *
 * Off. A mark costs one load and one branch.
 *
 * On (MS_MAIN_SPLIT=1). One [mainsplit] line per second of host time, printed
 * by the main thread at the end of a frame. The line holds the sums of the
 * second: the wall time and the CPU time of each section on that thread.
 *
 *   frame   ApplicationProcessing 0x00011238, one per game frame
 *   logic   from the call of HavokUpdate 0x004F0BF0 in MotorStorm::Update
 *           0x004EBD10 (return address 0x004EBE68) to the call of
 *           MotorStormRender::Render 0x00284564: the game logic update, the
 *           Havok step and the rest of Server::Update included
 *   havok   HavokUpdate 0x004F0BF0: all the world steps of the frame
 *   step    HavokSystem::Update 0x004F05D0: one world step
 *   render  MotorStormRender::Render 0x00284564: the command record of the RSX
 *   flip    cellGcmSetWaitFlip: the wait of the guest for the flip
 *
 * Each pair is wall_us/cpu_us, from the enter to the leave of the section. The
 * time of a section is inclusive: the inner sections ran inside it. Wall minus
 * CPU of a section is the time off the CPU inside it (waits and lost time).
 *
 * The hooks of the host code:
 *   frame_time.cpp          motorstorm_frame_time                 frame
 *   vehicle_step_log.cpp    motorstorm_observe_havok_update      logic (race site), havok
 *   vehicle_step_log.cpp    motorstorm_observe_havok_system_update   step
 *   pose_interpolation.cpp  motorstorm_pose_render                render
 *   cellGcmSys.c            cellGcmSetWaitFlip                    flip (under
 *                           MOTORSTORM_MAIN_SPLIT, set by native_world.cmake)
 *
 * The lifted tree reaches them through the bound stubs:
 *   ppu_recomp.cpp_000.cpp  func_00011238 -> motorstorm_frame_time
 *   ppu_recomp.cpp_002.cpp  func_004F0BF0 -> motorstorm_observe_havok_update
 *   ppu_recomp.cpp_002.cpp  func_004F05D0 -> motorstorm_observe_havok_system_update
 *   ppu_recomp.cpp_001.cpp  func_00284564 -> motorstorm_pose_render
 *   ppu_recomp.cpp_006.cpp  func_00D2A800 -> the HLE cellGcmSetWaitFlip
 *
 * Rule of the sections. A section ends at its leave, or when a section that
 * is not its child starts. Parent of each section: frame -> none; logic,
 * render and flip -> frame; havok -> logic or frame; step -> havok. A section
 * that starts with no parent open stands alone. A second frame closes the
 * sections of the frame before. The first thread that enters a frame is the
 * owner: the marks of the other threads do nothing.
 *
 * MS_RENDER_SPLIT (off; on with 1, only with MS_MAIN_SPLIT=1): the parts of
 * the render section. One [rendersplit] line follows each [mainsplit] line.
 * A part is the time of a hook of the host code inside an open render section
 * of the owner thread. A part inside another part keeps its time: the outer
 * part counts only its own time. guest is the render section minus the parts.
 *
 *   shadow    native_shadow_pass_scope, native_shadow_pass_list   shadow_pass.cpp
 *   bindauto  native_bind_auto, every mode                         bind_auto.cpp
 *   wait      motorstorm_job_marker_wait                           job_wait_adapter.cpp
 *   hle       ps3_hle_call                                         ppu_hle.cpp
 *   host      cellGcm_with_fifo_boundary, ppu_gcm_pump             cellGcmSys.c
 *
 * A hook outside a render section costs one load and one branch. A part that
 * is still open ends with the render section. A module that the build left
 * out has no hook: its part stays 0.
 *
 * The state is one object of the process. Every translation unit that
 * includes this header holds a copy with weak linkage (selectany on Windows):
 * the linker keeps one. The header is C11 and C++17.
 */
#ifndef MOTORSTORM_MAIN_SPLIT_H
#define MOTORSTORM_MAIN_SPLIT_H

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef MOTORSTORM_MAIN_SPLIT_FIXTURE
/* The check compiles the clock, the thread and the output of its fixture. */
#ifdef __cplusplus
extern "C" {
#endif
uint64_t main_split_fixture_now_us(void);
uint64_t main_split_fixture_cpu_us(void);
unsigned long main_split_fixture_thread(void);
void main_split_emit(const char* line);
#ifdef __cplusplus
}
#endif
#define MS_SPLIT_NOW_US() main_split_fixture_now_us()
#define MS_SPLIT_CPU_US() main_split_fixture_cpu_us()
#define MS_SPLIT_THREAD() main_split_fixture_thread()
#define MS_SPLIT_EMIT(line) main_split_emit(line)
#else
#if defined(_WIN32) || defined(__APPLE__)
/* Windows reads its clock through windows.h. Darwin reads it through the shim
 * of the vendor tree (runtime/platform/win32_compat.h, a unit of the runtime
 * library): the same calls, the same code. */
#ifdef _WIN32
/* NOMINMAX as the files that include windows.h for their own use: no min and
 * max macros. WIN32_LEAN_AND_MEAN stays to the file: it changes the headers
 * windows.h pulls in. */
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include "win32_compat.h"
#endif

static inline uint64_t main_split_now_us(void) {
    LARGE_INTEGER counter, frequency;
    QueryPerformanceCounter(&counter);
    QueryPerformanceFrequency(&frequency);
    /* Two steps: ticks * 1000000 can overflow. */
    const int64_t ticks = counter.QuadPart, hz = frequency.QuadPart;
    return (uint64_t)(ticks / hz) * 1000000ULL + (uint64_t)(ticks % hz) * 1000000ULL / (uint64_t)hz;
}

static inline uint64_t main_split_cpu_us(void) {
    FILETIME creation, exit, kernel, user;
    if (!GetThreadTimes(GetCurrentThread(), &creation, &exit, &kernel, &user)) return 0;
    const uint64_t k = ((uint64_t)kernel.dwHighDateTime << 32) | kernel.dwLowDateTime;
    const uint64_t u = ((uint64_t)user.dwHighDateTime << 32) | user.dwLowDateTime;
    return (k + u) / 10;  /* FILETIME holds 100 ns */
}

#define MS_SPLIT_THREAD() GetCurrentThreadId()
#else
/* Other hosts read the clocks of POSIX, as the shim of the vendor tree does
 * (ps3__mono_ns; win32_compat.c for the CPU time of the thread). The shim is
 * not included here: a check that compiles a file of src/motorstorm has no
 * path to it, and its GetThreadTimes is a function of a C file that such a
 * check does not link. */
#include <pthread.h>
#include <time.h>
#ifdef __linux__
#include <sys/syscall.h>
#include <unistd.h>
#endif

static inline uint64_t main_split_now_us(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000ULL + (uint64_t)ts.tv_nsec / 1000ULL;
}

static inline uint64_t main_split_cpu_us(void) {
#ifdef __linux__
    struct timespec ts;
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &ts) != 0) return 0;
    return (uint64_t)ts.tv_sec * 1000000ULL + (uint64_t)ts.tv_nsec / 1000ULL;
#else
    return 0;  /* the host has no CPU clock per thread: the line shows 0 */
#endif
}

static inline unsigned long main_split_thread(void) {
#ifdef __linux__
    return (unsigned long)syscall(SYS_gettid);  /* the kernel tid of the other logs */
#else
    /* Compared and printed only: any value that is unique per thread holds. */
    return (unsigned long)(uintptr_t)pthread_self();
#endif
}

#define MS_SPLIT_THREAD() main_split_thread()
#endif

#define MS_SPLIT_NOW_US() main_split_now_us()
#define MS_SPLIT_CPU_US() main_split_cpu_us()
#define MS_SPLIT_EMIT(line) fprintf(stderr, "%s\n", line)
#endif

/* The definitions: one in the program for C++, one per translation unit for C
 * (static inline; the object below is shared). */
#ifdef __cplusplus
#define MS_SPLIT_LINKAGE inline
#else
#define MS_SPLIT_LINKAGE static inline
#endif

#ifdef __cplusplus
extern "C" {
#endif

enum {
    MS_SPLIT_FRAME = 0,
    MS_SPLIT_LOGIC,
    MS_SPLIT_HAVOK,
    MS_SPLIT_STEP,
    MS_SPLIT_RENDER,
    MS_SPLIT_FLIP,
    MS_SPLIT_COUNT
};

/* The parts of the render section (MS_RENDER_SPLIT). */
enum {
    MS_PART_SHADOW = 0,   /* the shadow pass scope and list */
    MS_PART_BINDAUTO,     /* Technique::BindAutoParams, every mode of its module */
    MS_PART_WAIT,         /* the wait for a job marker */
    MS_PART_HLE,          /* the HLE calls of the guest */
    MS_PART_HOST,         /* the FIFO boundary and the pump on the calling thread */
    MS_PART_COUNT
};
/* The parts inside parts. A deeper part starts no timer. */
#define MS_PART_DEPTH_MAX 8

/* The parent bits of each section: the section number plus one, 0 is none. */
#define MS_SPLIT_PARENT_NONE 0u
/* No section: a scope that does nothing. */
#define MS_SPLIT_NONE (-1)
#define MS_SPLIT_PARENT_FRAME (1u << (MS_SPLIT_FRAME + 1))
#define MS_SPLIT_PARENT_LOGIC (1u << (MS_SPLIT_LOGIC + 1))
#define MS_SPLIT_PARENT_HAVOK (1u << (MS_SPLIT_HAVOK + 1))

/* A section starts. `section` is one of the sections above, or -1: nothing. */
MS_SPLIT_LINKAGE void main_split_enter(int section);
/* The innermost open section ends. Nothing is open: no effect. */
MS_SPLIT_LINKAGE void main_split_leave(void);
/* A part of the render section starts (MS_RENDER_SPLIT). The return value is
 * its token, or 0: no part. `part` is one of the parts above, or -1: nothing. */
MS_SPLIT_LINKAGE int main_split_part_enter(int part);
/* The part of a token ends. 0, or a token that is not the open part: no effect. */
MS_SPLIT_LINKAGE void main_split_part_leave(int token);

#ifdef __cplusplus
}  /* extern "C" */
#endif

/* The types. The shared object follows them. */

typedef struct MsSplitSection {
    uint64_t wall_us, cpu_us;  /* sums of the second */
    uint64_t count;            /* closes in the second */
} MsSplitSection;

typedef struct MsSplitState {
    int mode;        /* MS_SPLIT_UNREAD, _OFF or _ON */
    int owner_set;
    unsigned long owner;
    int depth;
    int stack[MS_SPLIT_COUNT + 1];
    uint64_t wall_at[MS_SPLIT_COUNT + 1], cpu_at[MS_SPLIT_COUNT + 1];
    uint64_t line_start_us;
    MsSplitSection section[MS_SPLIT_COUNT];
    /* MS_RENDER_SPLIT: the parts of the render section. */
    int render_depth;      /* open render sections of the owner: 0 or 1 */
    int part_mode;         /* MS_SPLIT_UNREAD, _OFF or _ON */
    int part_depth;        /* open parts: the token of the next part */
    int part_stack[MS_PART_DEPTH_MAX];
    uint64_t part_wall_at[MS_PART_DEPTH_MAX], part_cpu_at[MS_PART_DEPTH_MAX];
    uint64_t part_inner_wall[MS_PART_DEPTH_MAX], part_inner_cpu[MS_PART_DEPTH_MAX];  /* the parts inside */
    MsSplitSection part[MS_PART_COUNT];
} MsSplitState;

enum { MS_SPLIT_UNREAD = 0, MS_SPLIT_OFF = 1, MS_SPLIT_ON = 2 };

/* C linkage: the compiler of the game gives a C++ name to a global of a C++
 * file and a C name to the same global of a C file. Without the C linkage the
 * C file (the flip wait) and the C++ files hold two objects. */
#ifdef __cplusplus
extern "C" {
#endif
#ifdef _WIN32
__declspec(selectany)
#else
__attribute__((weak))
#endif
MsSplitState g_main_split
#ifdef __cplusplus
    = {};  /* C++ warns on {0} with the other fields missing; C11 has no {} */
#else
    = {0};
#endif
#ifdef __cplusplus
}
#endif

static const unsigned main_split_parents[MS_SPLIT_COUNT] = {
    MS_SPLIT_PARENT_NONE, /* frame */
    MS_SPLIT_PARENT_FRAME, /* logic */
    MS_SPLIT_PARENT_LOGIC | MS_SPLIT_PARENT_FRAME, /* havok */
    MS_SPLIT_PARENT_HAVOK, /* step */
    MS_SPLIT_PARENT_FRAME, /* render */
    MS_SPLIT_PARENT_FRAME, /* flip */
};

/* ---- The parts of the render section (MS_RENDER_SPLIT). ---- */

static inline void main_split_part_read_switch(MsSplitState* s) {
    const char* value = getenv("MS_RENDER_SPLIT");
    s->part_mode = MS_SPLIT_ON;
    const int off = value == NULL || strcmp(value, "0") == 0;
    const int on = !off && strcmp(value, "1") == 0;
    if (!on) {
        s->part_mode = MS_SPLIT_OFF;
        if (!off) {
            /* As MS_MAIN_SPLIT with a bad value: the line names the value. */
            char line[128];
            snprintf(line, sizeof line, "[rendersplit] MS_RENDER_SPLIT must be 0 or 1, got '%.20s'; the parts are off", value);
            MS_SPLIT_EMIT(line);
        }
    }
}

/* The innermost part closes. Its own time is its span minus the time of the
 * parts inside it. The whole span goes to the inner time of the part around it. */
static inline void main_split_part_close(MsSplitState* s, uint64_t now, uint64_t cpu) {
    const int top = s->part_depth - 1;
    MsSplitSection* own = &s->part[s->part_stack[top]];
    const uint64_t wall = now - s->part_wall_at[top], span_cpu = cpu - s->part_cpu_at[top];
    own->wall_us += wall - s->part_inner_wall[top];
    own->cpu_us += span_cpu - s->part_inner_cpu[top];
    ++own->count;
    s->part_depth = top;
    if (top > 0) {
        s->part_inner_wall[top - 1] += wall;
        s->part_inner_cpu[top - 1] += span_cpu;
    }
}

/* The line of the parts, after the line of the sections. guest is the render
 * section minus the parts. The parts ran inside the render section, so the
 * difference is never below 0: a clock that stands still keeps it there. */
static inline void main_split_part_line(const MsSplitState* s, uint64_t frames) {
    const MsSplitSection* part = s->part;
    uint64_t wall = 0, cpu = 0;
    int i;
    for (i = 0; i < MS_PART_COUNT; ++i) {
        wall += part[i].wall_us;
        cpu += part[i].cpu_us;
    }
    const uint64_t render_wall = s->section[MS_SPLIT_RENDER].wall_us, render_cpu = s->section[MS_SPLIT_RENDER].cpu_us;
    char line[512];
    snprintf(line, sizeof line,
             "[rendersplit] frames=%llu render=%llu/%llu shadow=%llu/%llu,%llu bindauto=%llu/%llu,%llu "
             "wait=%llu/%llu,%llu hle=%llu/%llu,%llu host=%llu/%llu,%llu guest=%llu/%llu tid=%lu",
             (unsigned long long)frames, (unsigned long long)render_wall, (unsigned long long)render_cpu,
             (unsigned long long)part[MS_PART_SHADOW].wall_us, (unsigned long long)part[MS_PART_SHADOW].cpu_us,
             (unsigned long long)part[MS_PART_SHADOW].count,
             (unsigned long long)part[MS_PART_BINDAUTO].wall_us, (unsigned long long)part[MS_PART_BINDAUTO].cpu_us,
             (unsigned long long)part[MS_PART_BINDAUTO].count,
             (unsigned long long)part[MS_PART_WAIT].wall_us, (unsigned long long)part[MS_PART_WAIT].cpu_us,
             (unsigned long long)part[MS_PART_WAIT].count,
             (unsigned long long)part[MS_PART_HLE].wall_us, (unsigned long long)part[MS_PART_HLE].cpu_us,
             (unsigned long long)part[MS_PART_HLE].count,
             (unsigned long long)part[MS_PART_HOST].wall_us, (unsigned long long)part[MS_PART_HOST].cpu_us,
             (unsigned long long)part[MS_PART_HOST].count,
             (unsigned long long)(render_wall > wall ? render_wall - wall : 0),
             (unsigned long long)(render_cpu > cpu ? render_cpu - cpu : 0), s->owner);
    MS_SPLIT_EMIT(line);
}

/* The innermost section closes. Its span is its inclusive time: the inner
 * sections ran inside it. The line prints only when nothing is open, so each
 * section of the second reached its close. */
static inline void main_split_close(MsSplitState* s, uint64_t now, uint64_t cpu) {
    const int top = s->depth - 1;
    const int section = s->stack[top];
    MsSplitSection* part = &s->section[section];
    part->wall_us += now - s->wall_at[top];
    part->cpu_us += cpu - s->cpu_at[top];
    ++part->count;
    s->depth = top;
    if (section != MS_SPLIT_RENDER) return;
    if (s->render_depth > 0) --s->render_depth;
    /* A part that is still open ends with its render section. */
    while (s->part_depth > 0) main_split_part_close(s, now, cpu);
}

static inline void main_split_open(MsSplitState* s, int section, uint64_t now, uint64_t cpu) {
    s->stack[s->depth] = section;
    s->wall_at[s->depth] = now;
    s->cpu_at[s->depth] = cpu;
    ++s->depth;
    if (section == MS_SPLIT_RENDER) ++s->render_depth;
}

static inline void main_split_read_switch(MsSplitState* s) {
    const char* value = getenv("MS_MAIN_SPLIT");
    s->mode = MS_SPLIT_ON;
    if (value == NULL || strcmp(value, "0") == 0) {
        s->mode = MS_SPLIT_OFF;
    } else if (strcmp(value, "1") != 0) {
        /* As [dt5] with MS_FIXED_STEP: the line names the bad value, the
         * feature is off. */
        char line[128];
        snprintf(line, sizeof line, "[mainsplit] MS_MAIN_SPLIT must be 0 or 1, got '%.20s'; the split is off", value);
        MS_SPLIT_EMIT(line);
        s->mode = MS_SPLIT_OFF;
    }
}

/* The line of the second, at the end of a frame that ends one second of host
 * time or more after the last line. The first frame only starts the second. */
static inline void main_split_line(MsSplitState* s, uint64_t now) {
    if (s->line_start_us == 0) {
        s->line_start_us = now;
        return;
    }
    const uint64_t wall = now - s->line_start_us;
    if (wall < 1000000ULL) return;
    const MsSplitSection* part = s->section;
    char line[512];
    snprintf(line, sizeof line,
             "[mainsplit] frames=%llu havok=%llu steps=%llu flips=%llu wall_us=%llu "
             "frame=%llu/%llu logic=%llu/%llu havok=%llu/%llu step=%llu/%llu render=%llu/%llu "
             "flip=%llu/%llu tid=%lu",
             (unsigned long long)part[MS_SPLIT_FRAME].count, (unsigned long long)part[MS_SPLIT_HAVOK].count,
             (unsigned long long)part[MS_SPLIT_STEP].count, (unsigned long long)part[MS_SPLIT_FLIP].count,
             (unsigned long long)wall,
             (unsigned long long)part[MS_SPLIT_FRAME].wall_us, (unsigned long long)part[MS_SPLIT_FRAME].cpu_us,
             (unsigned long long)part[MS_SPLIT_LOGIC].wall_us, (unsigned long long)part[MS_SPLIT_LOGIC].cpu_us,
             (unsigned long long)part[MS_SPLIT_HAVOK].wall_us, (unsigned long long)part[MS_SPLIT_HAVOK].cpu_us,
             (unsigned long long)part[MS_SPLIT_STEP].wall_us, (unsigned long long)part[MS_SPLIT_STEP].cpu_us,
             (unsigned long long)part[MS_SPLIT_RENDER].wall_us, (unsigned long long)part[MS_SPLIT_RENDER].cpu_us,
             (unsigned long long)part[MS_SPLIT_FLIP].wall_us, (unsigned long long)part[MS_SPLIT_FLIP].cpu_us,
             s->owner);
    MS_SPLIT_EMIT(line);
    if (s->part_mode == MS_SPLIT_ON) main_split_part_line(s, (uint64_t)part[MS_SPLIT_FRAME].count);
    memset(s->part, 0, sizeof s->part);
    memset(s->section, 0, sizeof s->section);
    s->line_start_us = now;
}

MS_SPLIT_LINKAGE void main_split_enter(int section) {
    MsSplitState* s = &g_main_split;
    if (s->mode == MS_SPLIT_UNREAD) main_split_read_switch(s);
    if (s->mode != MS_SPLIT_ON) return;
    if (section < 0) return;
    if (section == MS_SPLIT_FRAME) {
        if (!s->owner_set) {
            s->owner_set = 1;
            s->owner = MS_SPLIT_THREAD();
        } else if (MS_SPLIT_THREAD() != s->owner) {
            return;
        }
    } else if (!s->owner_set || MS_SPLIT_THREAD() != s->owner) {
        return;
    }
    const uint64_t now = MS_SPLIT_NOW_US(), cpu = MS_SPLIT_CPU_US();
    /* The sections that end here: a section keeps only a parent of itself.
     * A frame has no parent (its set is empty): a new frame closes them all. */
    const unsigned parents = main_split_parents[section];
    while (s->depth > 0 && (parents & (1u << (s->stack[s->depth - 1] + 1))) == 0)
        main_split_close(s, now, cpu);
    main_split_open(s, section, now, cpu);
}

MS_SPLIT_LINKAGE void main_split_leave(void) {
    MsSplitState* s = &g_main_split;
    if (s->mode != MS_SPLIT_ON || s->depth == 0) return;
    if (MS_SPLIT_THREAD() != s->owner) return;
    const uint64_t now = MS_SPLIT_NOW_US(), cpu = MS_SPLIT_CPU_US();
    const int closed = s->stack[s->depth - 1];
    main_split_close(s, now, cpu);
    /* The line prints at the end of a frame, not at the end of a flip that
     * waits outside a frame. The sums of that flip go to the next line. */
    if (s->depth == 0 && closed == MS_SPLIT_FRAME) main_split_line(s, now);
}

/* The switch of the parts is read at the first hook inside an open render
 * section. The checks that need no clock come first. */
MS_SPLIT_LINKAGE int main_split_part_enter(int part) {
    MsSplitState* s = &g_main_split;
    if (s->mode == MS_SPLIT_UNREAD) main_split_read_switch(s);
    if (s->mode != MS_SPLIT_ON || s->render_depth == 0 || part < 0) return 0;
    if (s->part_mode == MS_SPLIT_UNREAD) main_split_part_read_switch(s);
    if (s->part_mode != MS_SPLIT_ON) return 0;
    if (MS_SPLIT_THREAD() != s->owner) return 0;
    if (s->part_depth >= MS_PART_DEPTH_MAX) return 0;
    const uint64_t now = MS_SPLIT_NOW_US(), cpu = MS_SPLIT_CPU_US();
    const int top = s->part_depth;
    s->part_stack[top] = part;
    s->part_wall_at[top] = now;
    s->part_cpu_at[top] = cpu;
    s->part_inner_wall[top] = 0;
    s->part_inner_cpu[top] = 0;
    s->part_depth = top + 1;
    return top + 1;
}

MS_SPLIT_LINKAGE void main_split_part_leave(int token) {
    MsSplitState* s = &g_main_split;
    if (token <= 0 || token != s->part_depth) return;
    const uint64_t now = MS_SPLIT_NOW_US(), cpu = MS_SPLIT_CPU_US();
    main_split_part_close(s, now, cpu);
}

#ifdef __cplusplus
// A section from its construction to the end of the scope, on every return
// path. -1: no section (a mark that is not at its site).
struct MainSplitScope {
    explicit MainSplitScope(int section_value) : section(section_value) { main_split_enter(section); }
    ~MainSplitScope() {
        if (section >= 0) main_split_leave();
    }
    MainSplitScope(const MainSplitScope&) = delete;
    MainSplitScope& operator=(const MainSplitScope&) = delete;
    int section;
};

// A part of the render section from its construction to the end of the scope,
// on every return path, when a render section is open. A token of 0: no part.
struct MainSplitPart {
    MainSplitPart(const MainSplitPart&) = delete;
    MainSplitPart& operator=(const MainSplitPart&) = delete;
    explicit MainSplitPart(int part_value) : token(main_split_part_enter(part_value)) {}
    ~MainSplitPart() {
        if (token > 0) main_split_part_leave(token);
    }
    const int token;
};
#endif

#endif  /* MOTORSTORM_MAIN_SPLIT_H */
