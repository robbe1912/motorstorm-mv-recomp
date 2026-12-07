/* Authored harness of libs/spurs/spurs_lane_hold.h.
 *
 * Prints one record per rule to stdout. The check runs it with the switch off
 * and with SPURS_LANE_HOLD=1. The report lines go to stderr. The rule reads
 * two fields of the production structures; the harness stands them in with the
 * same names. Workload 1 is the waited workload, workload 0 is other work. */
#include <stdint.h>
#include <stdio.h>

struct SpursPmSlot { int busy; uint32_t wid; };
struct SpursInst { uint32_t nspus; struct SpursPmSlot slots[6]; };
#include "../libs/spurs/spurs_lane_hold.h"

#define RECORD "[lane_hold] "

static struct SpursInst g_instance;

/* Lanes with a bit in other run other work, lanes with a bit in waited run
 * the waited workload, the lanes below nspus without a bit are free. */
static struct SpursInst *lanes(uint32_t nspus, unsigned other, unsigned waited)
{
    g_instance.nspus = nspus;
    for (unsigned sn = 0; sn < 6; sn++) {
        g_instance.slots[sn].busy = (int)(((other | waited) >> sn) & 1u);
        g_instance.slots[sn].wid = (waited >> sn) & 1u;
    }
    return &g_instance;
}

static int hold(uint32_t nspus, unsigned other, unsigned waited, int wanted, int here)
{
    return spurs_lane_hold(lanes(nspus, other, waited), wanted, here);
}

int main(void)
{
    printf(RECORD "on=%d\n", spurs_lane_hold_on());

    /* Six lanes, five busy with other work, one free: the free lane is held. */
    printf(RECORD "free=%d\n", hold(6, 0x1f, 0, 1, 1));
    /* Four busy lanes leave two free: no lane is held. */
    printf(RECORD "four=%d\n", hold(6, 0x0f, 0, 1, 1));
    printf(RECORD "none=%d\n", hold(6, 0, 0, 1, 1));
    /* Lanes that run the waited workload are not counted. */
    printf(RECORD "beside=%d\n", hold(6, 0x0f, 0x10, 1, 1));
    printf(RECORD "beside_full=%d\n", hold(6, 0x1f, 0x20, 1, 1));
    /* No wait, or a lane that cannot run the waited workload: no lane is held. */
    printf(RECORD "no_wait=%d\n", hold(6, 0x1f, 0, -1, 0));
    printf(RECORD "no_wait_here=%d\n", hold(6, 0x1f, 0, -1, 1));
    printf(RECORD "lane_without_priority=%d\n", hold(6, 0x1f, 0, 1, 0));
    /* One lane cannot hold anything. Two to five lanes hold one lane. */
    printf(RECORD "one=%d\n", hold(1, 0, 0, 1, 1));
    printf(RECORD "two=%d\n", hold(2, 1, 0, 1, 1));
    printf(RECORD "two_free=%d\n", hold(2, 0, 0, 1, 1));
    printf(RECORD "three=%d\n", hold(3, 3, 0, 1, 1));
    printf(RECORD "three_one=%d\n", hold(3, 1, 0, 1, 1));
    printf(RECORD "four_lanes=%d\n", hold(4, 7, 0, 1, 1));
    printf(RECORD "five=%d\n", hold(5, 0x0f, 0, 1, 1));
    /* Lanes above the lane count of the instance are not counted. */
    printf(RECORD "above=%d\n", hold(4, 0x38, 0, 1, 1));

    /* The same configurations without the switch: the rule holds nothing. */
    struct { uint32_t nspus; unsigned other, waited; int wanted, here; } config[] = {
        {6, 0x1f, 0, 1, 1}, {6, 0x0f, 0, 1, 1}, {6, 0, 0, 1, 1}, {6, 0x0f, 0x10, 1, 1},
        {6, 0x1f, 0x20, 1, 1}, {6, 0x1f, 0, -1, 0}, {6, 0x1f, 0, -1, 1}, {6, 0x1f, 0, 1, 0},
        {1, 0, 0, 1, 1}, {2, 1, 0, 1, 1}, {2, 0, 0, 1, 1}, {3, 3, 0, 1, 1}, {3, 1, 0, 1, 1},
        {4, 7, 0, 1, 1}, {5, 0x0f, 0, 1, 1}, {4, 0x38, 0, 1, 1},
    };
    int held = 0;
    for (unsigned index = 0; index < sizeof config / sizeof config[0]; index++)
        held += hold(config[index].nspus, config[index].other, config[index].waited,
                     config[index].wanted, config[index].here) != 0;
    printf(RECORD "held=%d\n", held);

    /* The counters and the line: at most one line per second. */
    spurs_lane_hold_report(500);
    spurs_lane_hold_wait();
    spurs_lane_hold_wait();
    spurs_lane_hold_block();
    spurs_lane_hold_report(1500);
    spurs_lane_hold_wait();
    spurs_lane_hold_report(2400);
    spurs_lane_hold_report(2500);
    spurs_lane_hold_report(3500);
    return 0;
}
