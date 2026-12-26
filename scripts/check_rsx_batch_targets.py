"""Check production attachment slots after allocation failure and replacement."""
from pathlib import Path
import subprocess
import tempfile

from check_rsx_submit_draws import VIDEO, compile_c, function

FIXTURE = r'''#include <assert.h>
#include <stdint.h>
#include <string.h>
typedef uint32_t u32;
typedef u32 DXGI_FORMAT;
#define DXGI_FORMAT_R8G8B8A8_UNORM 28

typedef struct {
    unsigned is_vp, is_clear;
    u32 rt_off, rt_mrt[3], rt_w, rt_h, rt_fmt, cpu_pitch[4];
} D3D12DrawRecord;
static struct {
    D3D12DrawRecord draws[8];
    struct { u32 off, w, dxgi, pitch; } off_rt[8];
} s_d3d;
static int s_batch_color_slots[8][4];
static unsigned calls, bind_count;
static struct { int slot; unsigned draw, target; } binds[32];

static int off_rt_find(u32 off)
{
    for (int i = 0; off && i < 8; i++) if (s_d3d.off_rt[i].off == off) return i;
    return -1;
}
static int off_rt_get(u32 off, u32 w, u32 h, u32 fmt, u32 pitch)
{
    (void)h;
    calls++;
    int i = off_rt_find(off);
    if (i >= 0 && s_d3d.off_rt[i].w == w && s_d3d.off_rt[i].dxgi == fmt + 80)
        return i;
    if (off == 10 && w == 16 && fmt == 9) {
        assert(i >= 0);
        s_d3d.off_rt[i].off = 0;
        return -1;
    }
    if (i < 0) {
        for (i = 0; i < 8 && s_d3d.off_rt[i].off; i++) {}
        assert(i < 8);
    }
    s_d3d.off_rt[i].off = off;
    s_d3d.off_rt[i].w = w;
    s_d3d.off_rt[i].dxgi = fmt + 80;
    s_d3d.off_rt[i].pitch = pitch;
    return i;
}
static void cpu_surface_bind(int slot, const D3D12DrawRecord* dr, unsigned target)
{
    binds[bind_count].slot = slot;
    binds[bind_count].draw = (unsigned)(dr - s_d3d.draws);
    binds[bind_count++].target = target;
}
@TARGETS@
@FORMAT@

int main(void)
{
    const D3D12DrawRecord draws[] = {
        {1, 0, 10, {20,  0, 40},  8, 8, 9,  {64, 32,  0, 16}},
        {1, 0, 10, {20,  0, 40},  8, 8, 9,  {64, 32,  0, 16}},
        {0, 0, 60, { 0,  0,  0},  8, 8, 9,  { 8,  0,  0,  0}},
        {1, 1, 10, {20, 30, 40},  8, 8, 9,  {64, 32, 24, 16}},
        {1, 0, 10, { 0,  0,  0}, 16, 8, 9,  {64,  0,  0,  0}},
        {1, 0, 50, { 0,  0,  0},  8, 8, 9,  {32,  0,  0,  0}},
        {1, 0, 10, { 0,  0,  0}, 16, 8, 11, {64,  0,  0,  0}},
        {1, 0,  0, { 0,  0, 40},  8, 8, 9,  { 0,  0,  0, 16}},
    };
    const int expected[][4] = {
        {4, 1,-1, 2}, {4, 1,-1, 2}, {-1,-1,-1,-1}, {4, 1, 3, 2},
        {4,-1,-1,-1}, {0,-1,-1,-1}, { 4,-1,-1,-1}, {-1,-1,-1, 2},
    };
    memcpy(s_d3d.draws, draws, sizeof draws);
    batch_color_targets_prepare(8);
    for (unsigned d = 0; d < 8; d++)
        if (draws[d].is_vp)
            assert(memcmp(s_batch_color_slots[d], expected[d], sizeof expected[d]) == 0);
    assert(dr_rt_dxgi(&s_d3d.draws[0]) == 91);
    assert(dr_rt_dxgi(&s_d3d.draws[7]) == DXGI_FORMAT_R8G8B8A8_UNORM);
    assert(off_rt_find(60) == -1 && s_d3d.off_rt[3].pitch == 24);
    assert(calls == 11 && bind_count == 14);
    assert(binds[4].draw == 1 && binds[4].target == 1 && binds[4].slot == 1);
    assert(binds[8].draw == 3 && binds[8].target == 2 && binds[8].slot == 3);
    assert(binds[10].draw == 4 && binds[10].slot == -1);
    assert(binds[11].draw == 5 && binds[11].slot == 0);
    assert(binds[12].draw == 6 && binds[12].slot == 4);
    return 0;
}
'''


def main():
    backend = (VIDEO / 'rsx_d3d12_backend.c').read_text(encoding='utf-8')
    targets = (VIDEO / 'rsx_d3d12_batch_targets.inc').read_text(encoding='utf-8')
    code = FIXTURE.replace('@TARGETS@', targets)
    code = code.replace('@FORMAT@', function(backend, 'static DXGI_FORMAT dr_rt_dxgi('))
    with tempfile.TemporaryDirectory(prefix='batch-targets-') as name:
        out = Path(name)
        source = out / 'check.c'
        source.write_text(code, encoding='utf-8')
        exe = out / 'check.exe'
        compile_c(source, exe, out)
        subprocess.run([str(exe)], check=True, timeout=5)
    print('PASS: attachment order, failed replacement, slot reuse and host format')


if __name__ == '__main__':
    main()
