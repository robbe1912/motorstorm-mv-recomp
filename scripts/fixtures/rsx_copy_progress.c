/* The copy engine (NV0039) of cellGcmSys.c with authored memory: the vertex helpers must have ended their jobs before the
 * first byte changes. The runner puts the state and the two functions of the production file into copy_engine.inc. */
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uint8_t u8;
typedef uint32_t u32;
typedef uint64_t u64;
#include "rsx_commands.h"

static u8 memory[0x10000];
u8* vm_base = memory;
void (*g_rsx_before_progress)(int what);
static u32 cellGcmResolveLocated(int local, u32 offset) { return offset < 0x8000u ? offset + (local ? 0x8000u : 0u) : 0xFFFFFFFFu; }
#include "copy_engine.inc"

enum { FROM = 0x1000, TO = 0x2000, LINE = 64 };
static int calls, early, other;
static void before(int what)
{
    calls++;
    other += what != RSX_PROGRESS_GUEST_WRITE;
    for (u32 i = 0; i < 0x1000u; i++) if (memory[0x8000u + TO + i] != 0xEE) { early++; return; }
}
/* The words of libgcm on the subchannel of the copy engine. */
static void copy(u32 from, u32 lines, u32 pitch_in, u32 pitch_out)
{
    const u32 words[][2] = { {0x0184, 0xFEED0001u}, {0x0188, 0xFEED0000u}, {0x030C, from}, {0x0310, TO}, {0x0314, pitch_in},
                             {0x0318, pitch_out}, {0x031C, LINE}, {0x0320, lines}, {0x0324, 0x0101}, {0x0328, 0} };
    for (u32 i = 0; i < 0x4000u; i++) memory[i] = (u8)(i * 31u + (i >> 8));
    memset(memory + 0x8000u, 0xEE, 0x8000);
    calls = 0;
    for (u32 i = 0; i < sizeof words / sizeof words[0]; i++) gcm_nv0039_method(words[i][0], words[i][1]);
}
int main(void)
{
    static const u32 shapes[][3] = { {1, LINE, LINE}, {16, LINE, LINE}, {16, 96, 128}, {3, 128, LINE} };   /* lines, pitches */
    int bad = 0;
    g_rsx_before_progress = before;
    for (u32 s = 0; s < 4; s++) {
        copy(FROM, shapes[s][0], shapes[s][1], shapes[s][2]);
        if (calls != 1) { printf("FAIL shape %u: %d calls\n", (unsigned)s, calls); bad = 1; }
        for (u32 y = 0; y < shapes[s][0]; y++)
            if (memcmp(memory + 0x8000u + TO + y * shapes[s][2], memory + FROM + y * shapes[s][1], LINE)) { printf("FAIL shape %u: the bytes\n", (unsigned)s); bad = 1; break; }
    }
    copy(0x9000, 1, LINE, LINE);   /* no address: nothing is written, and nothing has to end */
    if (calls || memory[0x8000u + TO] != 0xEE) { puts("FAIL a copy from nowhere"); bad = 1; }
    if (early) { puts("FAIL the copy wrote before the jobs ended"); bad = 1; }
    if (other) { puts("FAIL another kind of progress"); bad = 1; }
    if (!bad) puts("copy engine: the jobs end before the first byte");
    return bad;
}
