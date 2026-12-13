/* Fixture of check_video_out_device_info.py: runs the production
 * cellVideoOutGetDeviceInfo on a guest buffer and checks the SDK layout of
 * what it writes (colour-info block at +0x0C, modes from +0x20, big-endian
 * refresh rates, no write past the end of the struct). */
#include <stdint.h>
#include <stdio.h>
#include <string.h>

uint8_t *vm_base;

#include "cellVideoOut.c"

static int failures;
#define CHECK(cond, what) do { if (!(cond)) { printf("FAIL %s\n", what); failures++; } } while (0)

int main(void)
{
    static uint8_t memory[0x4000];
    const uint32_t ea = 0x1000;
    vm_base = memory;
    memset(memory, 0xA5, sizeof memory);

    s32 result = cellVideoOutGetDeviceInfo(CELL_VIDEO_OUT_PRIMARY, 0,
                                           (CellVideoOutDeviceInfo *)(uintptr_t)ea);
    const uint8_t *info = memory + ea;
    CHECK(result == CELL_OK, "call returns CELL_OK");

    const unsigned count = info[4];
    CHECK(count >= 1 && count <= 32, "mode count at +0x04");

    int colour_clear = 1;
    for (unsigned i = 0; i < 0x14; i++) colour_clear &= info[0x0C + i] == 0;
    CHECK(colour_clear, "colour-info block at +0x0C holds no mode bytes");

    int found_720 = 0, modes_valid = 1, rates_valid = 1;
    for (unsigned i = 0; i < count && i < 32; i++) {
        const uint8_t *mode = info + 0x20 + 8 * i;
        const unsigned id = mode[0], scan = mode[1];
        const unsigned rates = (unsigned)mode[6] << 8 | mode[7];   /* big-endian */
        if (!(id == CELL_VIDEO_OUT_RESOLUTION_1080 || id == CELL_VIDEO_OUT_RESOLUTION_720 ||
              id == CELL_VIDEO_OUT_RESOLUTION_480 || id == CELL_VIDEO_OUT_RESOLUTION_576) ||
            scan != CELL_VIDEO_OUT_SCAN_MODE_PROGRESSIVE)
            modes_valid = 0;
        if (rates == 0 || (rates & ~(unsigned)(CELL_VIDEO_OUT_REFRESH_RATE_59_94HZ |
                                               CELL_VIDEO_OUT_REFRESH_RATE_50HZ)))
            rates_valid = 0;
        if (id == CELL_VIDEO_OUT_RESOLUTION_720 && (rates & CELL_VIDEO_OUT_REFRESH_RATE_59_94HZ))
            found_720 = 1;
    }
    CHECK(modes_valid, "modes from +0x20 hold known progressive resolutions");
    CHECK(rates_valid, "every mode has big-endian refresh-rate flags");
    CHECK(found_720, "720p at 59.94 Hz is offered");

    int tail_clear = 1;
    for (unsigned i = 0x20 + 8 * count; i < 0x120; i++) tail_clear &= info[i] == 0;
    CHECK(tail_clear, "unused mode slots are cleared");
    int outside_kept = 1;
    for (unsigned i = 0x120; i < 0x200; i++) outside_kept &= info[i] == 0xA5;
    for (unsigned i = 1; i <= 0x40; i++) outside_kept &= info[-(int)i] == 0xA5;
    CHECK(outside_kept, "no write outside the struct");

    printf("failures=%d modes=%u\n", failures, count);
    return failures ? 1 : 0;
}
