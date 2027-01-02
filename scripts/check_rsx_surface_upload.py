"""First fill of a GPU surface from guest memory (#349).

off_rt_get seeds a new render target from guest memory. The guest bytes a
texel come from the guest surface format, the inverse of the readback: B8 is
one guest byte a texel in RGBA8 host storage, rows follow the recorded surface
pitch. The fixture compiles the production header and fills exact-size guest
buffers for every format with a guest layout, odd and padded widths and
pitches, then reads them back through rsx_surface_readback_rows. Mutants of
the fill must each fail a named state. The wiring of off_rt_get is checked in
the backend source.

RSX_RT_FILL_THREADS: rsx_rt_fill_rows gives the rows to several threads. It must
write the same bytes as rsx_surface_upload_rows, refuse the same arguments, let
other threads take a part, and return only when every part is done.
"""
import os
from pathlib import Path
import subprocess
import tempfile
from check_rsx_submit_draws import VIDEO, compile_c, function

FIXTURE = r'''#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "rsx_surface_readback.h"
static unsigned rng = 12345u;
static unsigned char next_byte(void) { rng = rng * 1103515245u + 12345u; return (unsigned char)(rng >> 16); }
static int fails;
static const char *reported[16];
static void fail(const char *state, unsigned f, unsigned w, unsigned h, unsigned p) {
    fails++;   /* the first failure of each state is printed */
    for (unsigned i = 0; i < 16; i++) {
        if (reported[i] && !strcmp(reported[i], state)) return;
        if (!reported[i]) { reported[i] = state; break; }
    }
    fprintf(stderr, "FAIL %s: fmt=0x%X %ux%u pitch=%u\n", state, f, w, h, p);
}
/* Guest bytes a texel, written down here rather than taken from the header. */
static unsigned guest_bpp(unsigned f) {
    switch (f & 31u) { case 4: case 5: case 8: case 13: return 4; case 9: return 1;
                       case 11: return 8; case 12: return 16; default: return 0; }
}
static unsigned host_bpp(unsigned f) { return (f & 31u) == 9 ? 4 : guest_bpp(f); }
static void one(unsigned f, unsigned w, unsigned h, unsigned pad) {
    unsigned bpp = guest_bpp(f), hb = host_bpp(f), row = w * bpp, pitch = row + pad;
    unsigned hrow = w * hb, hp = (hrow + 255u) & ~255u, k = f & 31u;
    size_t gsize = (size_t)(h - 1) * pitch + row, hsize = (size_t)hp * h;
    unsigned char *g = malloc(gsize), *d = malloc(hsize), *back = malloc(gsize);
    if (!g || !d || !back) { fprintf(stderr, "out of memory\n"); exit(2); }
    for (size_t i = 0; i < gsize; i++) g[i] = next_byte();
    memset(d, 0xCD, hsize);
    if (rsx_surface_upload_rows(d, hsize, hp, g, gsize, pitch, w, h, f) != 0) {
        fail("exact bound", f, w, h, pitch);
        goto done;
    }
    for (unsigned y = 0; y < h; y++)
        for (unsigned i = hrow; i < hp; i++)
            if (d[(size_t)y * hp + i] != 0xCD) { fail("host padding untouched", f, w, h, pitch); y = h; break; }
    for (unsigned y = 0; y < h; y++)
        for (unsigned x = 0; x < w; x++) {
            const unsigned char *s = g + (size_t)y * pitch, *t = d + (size_t)y * hp;
            int bad = 0;
            if (k == 9)
                bad = t[x*4] != s[x] || t[x*4+1] != s[x] || t[x*4+2] != s[x] || t[x*4+3] != 255;
            else if (k == 13)
                bad = t[x*4] != s[x*4+3] || t[x*4+1] != s[x*4+2] || t[x*4+2] != s[x*4+1] || t[x*4+3] != s[x*4];
            else if (k == 8)
                bad = t[x*4] != s[x*4+1] || t[x*4+1] != s[x*4+2] || t[x*4+2] != s[x*4+3] || t[x*4+3] != s[x*4];
            if (bad) { fail(k == 9 ? "b8 texels" : k == 13 ? "float32 order" : "argb texels", f, w, h, pitch); y = h; break; }
        }
    if (k != 13) {   /* F_X32 is filled but not read back */
        memcpy(back, g, gsize);
        for (unsigned y = 0; y < h; y++) memset(back + (size_t)y * pitch, 0x5A, row);
        if (rsx_surface_readback_rows(back, gsize, pitch, d, hsize, hp, w, h, f) != 0) {
            fail("round trip", f, w, h, pitch);
        } else {
            for (size_t i = 0; i < gsize; i++) {
                size_t in_row = i % pitch;
                unsigned char want = g[i];
                if (in_row < row && (k == 4 || k == 5) && in_row % 4 == 0) want = 255;   /* X byte */
                if (in_row >= row && h > 1 && i < (size_t)(h - 1) * pitch + row) want = g[i];
                if (back[i] != want) { fail("round trip", f, w, h, pitch); break; }
            }
        }
    }
    if (rsx_surface_upload_rows(d, hsize, hp, g, gsize - 1, pitch, w, h, f) != -1)
        fail("short guest", f, w, h, pitch);
    if (rsx_surface_upload_rows(d, hsize, hp, g, gsize, row - 1, w, h, f) != -1)
        fail("short pitch", f, w, h, pitch);
    if (rsx_surface_upload_rows(d, (size_t)(h - 1) * hp + hrow - 1, hp, g, gsize, pitch, w, h, f) != -1)
        fail("short host", f, w, h, pitch);
done:
    free(g); free(d); free(back);
}
int main(void) {
    static const unsigned formats[] = { 4, 5, 8, 9, 11, 12, 13, 0x149 /* B8 with the upper bits */ };
    static const unsigned widths[] = { 1, 3, 64, 257, 320 };
    static const unsigned heights[] = { 1, 2, 5 };
    static const unsigned pads[] = { 0, 1, 7, 64 };
    for (unsigned a = 0; a < sizeof formats / sizeof formats[0]; a++)
        for (unsigned b = 0; b < sizeof widths / sizeof widths[0]; b++)
            for (unsigned c = 0; c < sizeof heights / sizeof heights[0]; c++)
                for (unsigned e = 0; e < sizeof pads / sizeof pads[0]; e++)
                    one(formats[a], widths[b], heights[c], pads[e]);
    static const unsigned none[] = { 1, 2, 3, 10, 14, 15, 16 };
    unsigned char g[64] = {0}, d[256] = {0};
    for (unsigned i = 0; i < sizeof none / sizeof none[0]; i++)
        if (rsx_surface_upload_bpp(none[i]) || rsx_surface_upload_rows(d, sizeof d, 256, g, sizeof g, 16, 4, 1, none[i]) != -1)
            fail("no guest layout", none[i], 4, 1, 16);
    printf("%s\n", fails ? "FAILED" : "ok");
    return fails ? 1 : 0;
}
'''

THREADS = r'''#ifndef _WIN32
#define _GNU_SOURCE
#include <pthread.h>
#include <time.h>
#endif
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "rsx_surface_readback.h"
#ifdef _WIN32
#include <windows.h>
static unsigned long me(void) { return GetCurrentThreadId(); }
static void nap(void) { Sleep(3); }
static void after(DWORD (WINAPI *what)(void *)) { HANDLE t = CreateThread(NULL, 0, what, NULL, 0, NULL); if (t) CloseHandle(t); }
#define THREAD static DWORD WINAPI
#else
static unsigned long me(void) { return (unsigned long)pthread_self(); }
static void nap(void) { struct timespec t = {0, 3000000}; nanosleep(&t, NULL); }
static void after(void *(*what)(void *)) { pthread_t t; if (!pthread_create(&t, NULL, what, NULL)) pthread_detach(t); }
#define THREAD static void *
#endif
/* Each part passes here. The parts of other threads are slow when `slow` is set. */
static unsigned long caller; static int slow; static long elsewhere;
/* The gate: a helper that has a part stays in it until the gate opens. */
enum { NO_GATE, CLOSED, OPEN };
static int gate = NO_GATE; static long held;
static long get(long *p) { return __atomic_load_n(p, __ATOMIC_SEQ_CST); }
static int gate_is(void) { return __atomic_load_n(&gate, __ATOMIC_SEQ_CST); }
THREAD open_gate(void *unused) { (void)unused; for (int i = 0; i < 40; i++) nap(); __atomic_store_n(&gate, OPEN, __ATOMIC_SEQ_CST); return 0; }
static int spy(void *gpu, size_t gpu_bytes, unsigned gpu_pitch, const void *guest, size_t guest_bytes, unsigned guest_pitch,
               unsigned w, unsigned h, unsigned f) {
    if (me() != caller) __atomic_fetch_add(&elsewhere, 1, __ATOMIC_SEQ_CST);
    if (slow) nap();
    if (gate_is() == CLOSED) {
        if (me() != caller) { __atomic_fetch_add(&held, 1, __ATOMIC_SEQ_CST); while (gate_is() == CLOSED) nap(); }
        else for (int i = 0; i < 1000 && !get(&held) && gate_is() == CLOSED; i++) nap();   /* the caller leaves a part to a helper */
    }
    return rsx_surface_upload_rows(gpu, gpu_bytes, gpu_pitch, guest, guest_bytes, guest_pitch, w, h, f);
}
#define rsx_surface_upload_rows spy
#include "rsx_rt_fill.h"
#undef rsx_surface_upload_rows
static int fails;
static void fail(const char *state, unsigned f, unsigned w, unsigned h, int threads) {
    if (fails++ < 12) fprintf(stderr, "FAIL %s: fmt=0x%X %ux%u threads=%d\n", state, f, w, h, threads);
}
static void one(unsigned f, unsigned w, unsigned h, unsigned pad, int threads) {
    const unsigned pitch = w * rsx_surface_upload_bpp(f) + pad, row = w * rsx_surface_upload_bpp(f);
    const unsigned hrow = w * rsx_surface_upload_host_bpp(f), hp = (hrow + 255u) & ~255u;
    const size_t gsize = (size_t)(h - 1) * pitch + row, hsize = (size_t)(h - 1) * hp + hrow, guard = 64;
    unsigned char *g = malloc(gsize), *a = malloc(hsize + 2 * guard), *b = malloc(hsize + 2 * guard);
    if (!g || !a || !b) { fprintf(stderr, "out of memory\n"); exit(2); }
    for (size_t i = 0; i < gsize; i++) g[i] = (unsigned char)(i * 2654435761u >> 13);
    memset(a, 0xCD, hsize + 2 * guard); memset(b, 0xCD, hsize + 2 * guard);
    if (rsx_surface_upload_rows(a + guard, hsize, hp, g, gsize, pitch, w, h, f) ||
        rsx_rt_fill_rows(b + guard, hsize, hp, g, gsize, pitch, w, h, f, threads)) fail("accepted", f, w, h, threads);
    if (memcmp(a, b, hsize + 2 * guard)) fail("same bytes", f, w, h, threads);
    if (rsx_rt_fill_rows(b + guard, hsize, hp, g, gsize - 1, pitch, w, h, f, threads) != -1) fail("short guest", f, w, h, threads);
    if (rsx_rt_fill_rows(b + guard, hsize - 1, hp, g, gsize, pitch, w, h, f, threads) != -1) fail("short host", f, w, h, threads);
    if (rsx_rt_fill_rows(b + guard, hsize, hp, g, gsize, row - 1, w, h, f, threads) != -1) fail("short pitch", f, w, h, threads);
    free(g); free(a); free(b);
}
/* A helper is inside of a part, and the gate opens after 120 ms. A caller that waits comes back after that. One that does
 * not is back before: the process ends here, while the helper still waits at the gate and has touched nothing. */
static void waits(void) {
    static unsigned char g[64 * 1000], d[256 * 1000];
    gate = CLOSED;
    after(open_gate);
    const int answer = rsx_rt_fill_rows(d, sizeof d, 256, g, sizeof g, 64, 64, 1000, 9, 4);
    if (gate_is() == CLOSED) { fail("the caller waits", 9, 64, 1000, 4); fflush(stderr); _Exit(1); }
    if (answer) fail("accepted", 9, 64, 1000, 4);
    if (!get(&held)) fail("other threads take parts", 9, 64, 1000, 4);
    gate = NO_GATE;
}
int main(void) {
    static const unsigned formats[] = {5, 8, 9, 11, 13}, heights[] = {1, 63, 64, 65, 200, 1000};
    static const int counts[] = {-1, 0, 1, 2, 4, 8, 20};
    caller = me();
    waits();
    for (unsigned a = 0; a < sizeof formats / sizeof *formats; a++)
        for (unsigned b = 0; b < sizeof heights / sizeof *heights; b++)
            for (unsigned c = 0; c < sizeof counts / sizeof *counts; c++)
                one(formats[a], 257, heights[b], a & 1 ? 0 : 16, counts[c]);
    if (rsx_rt_fill_rows(NULL, 64, 64, "x", 1, 1, 1, 1, 9, 4) != -1 || rsx_rt_fill_rows(&fails, 4, 4, "x", 1, 1, 1, 0, 9, 4) != -1)
        fail("nothing to fill", 9, 1, 0, 4);
    elsewhere = 0;
    for (int i = 0; i < 20; i++) one(9, 64, 1000, 0, 1);
    if (get(&elsewhere)) fail("one thread", 9, 64, 1000, 1);
    slow = 1;
    for (int i = 0; i < 10; i++) one(9, 64, 1000, 0, 4);
    if (!get(&elsewhere)) fail("other threads take parts", 9, 64, 1000, 4);
    printf("%s\n", fails ? "FAILED" : "ok");
    return fails ? 1 : 0;
}
'''
WAIT = (('WaitForThreadpoolWorkCallbacks(work,TRUE);CloseThreadpoolWork(work);', '') if os.name == 'nt' else
        ('while(count)pthread_join(started[--count],NULL);', 'while(count)pthread_detach(started[--count]);'))
THREAD_MUTANTS = (
    ('the last part has 64 rows', 'f->height-y<RSX_RT_FILL_ROWS?f->height-y:RSX_RT_FILL_ROWS', 'RSX_RT_FILL_ROWS', 'accepted'),
    ('guest rows with the host pitch', 'guest_at=(size_t)y*f->guest_pitch', 'guest_at=(size_t)y*f->width', 'same bytes'),
    ('a row less for each part', 'f->guest_pitch,f->width,rows,f->format)', 'f->guest_pitch,f->width,rows>1?rows-1:1,f->format)', 'same bytes'),
    ('a part ignores the end of the guest bytes', 'f->guest_bytes-guest_at', 'f->guest_bytes', 'short guest'),
    ('a part ignores the end of the buffer', 'f->gpu_bytes-gpu_at', 'f->gpu_bytes', 'short host'),
    ('a refusal is lost', 'return f.failed?-1:0;', 'return 0;', 'short pitch'),
    ('the caller works alone', 'i<threads;i++)', 'i<1;i++)', 'other threads take parts'),
    ('the caller does not wait', *WAIT, 'the caller waits'),
)
UPLOAD = 'static inline int rsx_surface_upload_rows('
MUTANTS = (
    ('B8 read as four guest bytes', 'return (format&31u)==13 ? 4 : rsx_surface_readback_bpp(format);',
     'return (format&31u)==13 ? 4 : rsx_surface_readback_host_bpp(format);', 'exact bound'),
    ('B8 blue byte missing', 'd[x*4]=d[x*4+1]=d[x*4+2]=s[x];', 'd[x*4]=d[x*4+1]=s[x];', 'b8 texels'),
    ('B8 alpha from the guest', 'd[x*4+3]=255;}', 'd[x*4+3]=s[x];}', 'b8 texels'),
    ('rows ignore the guest pitch', 'const unsigned char *s=(const unsigned char *)guest+(size_t)y*guest_pitch;',
     'const unsigned char *s=(const unsigned char *)guest+(size_t)y*row;', 'b8 texels'),
    ('guest bound off by one byte', '(uint64_t)(height-1)*guest_pitch+row>guest_bytes||',
     '(uint64_t)(height-1)*guest_pitch+row>guest_bytes+1||', 'short guest'),
    ('no pitch bound', 'if(guest_pitch<row||gpu_pitch<host_row||', 'if(gpu_pitch<host_row||', 'short pitch'),
    ('half floats not swapped', '{d[i]=s[i+1];d[i+1]=s[i];}', '{d[i]=s[i];d[i+1]=s[i+1];}', 'round trip'),
    ('F_X32 not swapped', 'else if(f==12||f==13)', 'else if(f==12)', 'float32 order'),
    ('ARGB channels rotated', '{d[x*4]=s[x*4+1];d[x*4+1]=s[x*4+2];d[x*4+2]=s[x*4+3];d[x*4+3]=s[x*4];}',
     '{d[x*4]=s[x*4];d[x*4+1]=s[x*4+1];d[x*4+2]=s[x*4+2];d[x*4+3]=s[x*4+3];}', 'argb texels'),
)


def mutate(header, old, new):
    """Replace once, inside the fill functions only (the readback has look-alike lines)."""
    start = header.index('static inline unsigned rsx_surface_upload_bpp(')
    tail = header[start:]
    assert tail.count(old) == 1, old
    return header[:start] + tail.replace(old, new, 1)


def wiring(backend):
    get = function(backend, 'static int off_rt_get(u32 off, u32 w, u32 h, u32 rsx_fmt, u32 guest_pitch, u32 guest_address)')
    for text in ('u32 gbpp = want_fmt == rsx_surface_dxgi(rsx_fmt) ? rsx_surface_upload_bpp(rsx_fmt) : 0u;',
                 'u32 bpp = gbpp ? rsx_surface_upload_host_bpp(rsx_fmt) : 4u;',
                 'u32 gpitch = (gbpp && guest_pitch >= grow) ? guest_pitch : grow;',
                 'const int threads = (u64)w * h >= RT_FILL_TEXELS ? off_rt_fill_threads() : 1;',
                 'rsx_rt_fill_rows(mp, (size_t)pitch * h, pitch, sp,',
                 '(size_t)(h - 1) * gpitch + grow, gpitch, w, h, rsx_fmt, threads)',
                 'const u8* srow = sp + (u64)y * gpitch;',
                 'csrc.PlacedFootprint.Footprint.RowPitch = pitch;'):
        assert get.count(text) == 1, f'off_rt_get: {text}'
    assert '* w * bpp' not in get, 'off_rt_get: guest rows sized from the host format'
    frame = function(backend, 'static void render_frame(void)')
    assert frame.count('off_rt_get(') == 2
    assert 'off_rt_get(dr->rt_off, dr->rt_w, dr->rt_h, dr->rt_fmt, dr->cpu_pitch[0], dr->cpu_address[0]);' in frame
    assert 'off_rt_get(dr->rt_mrt[_m], dr->rt_w, dr->rt_h, dr->rt_fmt, dr->cpu_pitch[_m + 1], dr->cpu_address[_m + 1]);' in frame
    threads = function(backend, 'static int off_rt_fill_threads(void)')
    assert 'getenv("RSX_RT_FILL_THREADS")' in threads and ": 1;" in threads, 'the switch is off by default'
    dxgi = function(backend, 'static DXGI_FORMAT rsx_surface_dxgi(u32 fmt)')
    for case in ('case 0x0B: return DXGI_FORMAT_R16G16B16A16_FLOAT;',
                 'case 0x0C: return DXGI_FORMAT_R32G32B32A32_FLOAT;',
                 'case 0x0D: return DXGI_FORMAT_R32_FLOAT;',
                 'default:   return DXGI_FORMAT_R8G8B8A8_UNORM;'):
        assert case in dxgi, f'rsx_surface_dxgi: {case}'   # host bytes a texel of the fill


def main():
    backend = (VIDEO / 'rsx_d3d12_backend.c').read_text(encoding='utf-8')
    wiring(backend)
    header = (VIDEO / 'rsx_surface_readback.h').read_text(encoding='utf-8')
    assert header.count(UPLOAD) == 1
    with tempfile.TemporaryDirectory(prefix='surface-upload-') as directory:
        out = Path(directory)

        def run(name, text):
            case = out / name; case.mkdir()
            unit = case / 'test.c'; exe = case / 'test.exe'
            (case / 'rsx_surface_readback.h').write_text(text, encoding='utf-8')
            unit.write_text(FIXTURE, encoding='utf-8')
            compile_c(unit, exe, case)
            return subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)

        r = run('production', header)
        if r.returncode != 0 or r.stdout.strip() != 'ok':
            raise RuntimeError(f'production: {r.returncode} {r.stdout} {r.stderr}')
        for i, (name, old, new, state) in enumerate(MUTANTS):
            r = run(f'mutant{i}', mutate(header, old, new))
            if r.returncode == 0 or f'FAIL {state}:' not in r.stderr:
                raise RuntimeError(f'{name} mutant not exposed by "{state}": {r.returncode} {r.stderr}')

        fill = (VIDEO / 'rsx_rt_fill.h').read_text(encoding='utf-8')

        def run_threads(name, text):
            case = out / name; case.mkdir()
            unit = case / 'test.c'; exe = case / 'test.exe'
            (case / 'rsx_surface_readback.h').write_text(header, encoding='utf-8')
            (case / 'rsx_rt_fill.h').write_text(text, encoding='utf-8')
            unit.write_text(THREADS, encoding='utf-8')
            compile_c(unit, exe, case)
            return subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)

        r = run_threads('threads', fill)
        if r.returncode != 0 or r.stdout.strip() != 'ok':
            raise RuntimeError(f'threads: {r.returncode} {r.stdout} {r.stderr}')
        for i, (name, old, new, state) in enumerate(THREAD_MUTANTS):
            places = 2 if name == 'the caller works alone' else 1
            assert fill.count(old) == places, f'{name}: {fill.count(old)} places'
            r = run_threads(f'threads{i}', fill.replace(old, new))
            if r.returncode != 1 or f'FAIL {state}:' not in r.stderr:
                raise RuntimeError(f'{name} mutant not exposed by "{state}": {r.returncode} {r.stderr}')
    print(f'PASS: guest-format surface fill, 8 formats x 60 layouts, {len(MUTANTS)} mutants exposed; '
          f'the same bytes on several threads, {len(THREAD_MUTANTS)} mutants exposed')


if __name__ == '__main__':
    main()
