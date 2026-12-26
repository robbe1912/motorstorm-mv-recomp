/* Role of a thread after each lane event (src/motorstorm/job_trace.h).
 *
 * A kick comes from the thread that published a job: a game thread, a lane
 * thread or the coordinator thread. The thread keeps its role at the kick, so
 * the events of a game thread stay events of a PPU thread. A pass names the
 * coordinator thread (role 2). The events of a lane thread name the lane.
 *
 * argv[1] selects the thread: game, coordinator or lane. The program prints one
 * line per event of the thread: kind, role and lane bits of the code word.
 *
 * Run: python scripts/check_job_trace.py */
#define _CRT_SECURE_NO_WARNINGS
#define MOTORSTORM_JOB_WAIT_FIXTURE 1
#include "job_trace.h"

#include <cstdio>
#include <cstring>

int main(int argc, char** argv) {
    using namespace motorstorm::job_trace;
    const char* const thread = argc > 1 ? argv[1] : "";
    if (std::strcmp(thread, "game") == 0) {
        event(kWaitStart, 0x8AC670);
        lane_hook(0, kLaneKick, 0, 0);
        event(kWaitEnd, 10);
    } else if (std::strcmp(thread, "coordinator") == 0) {
        lane_hook(0, kLanePass, 0xFF, 0);
        lane_hook(0, kLaneKick, 0, 0);
    } else if (std::strcmp(thread, "lane") == 0) {
        lane_hook(3, kLaneRunBegin, 5, 0);
        lane_hook(0, kLaneKick, 0, 0);
        lane_hook(3, kLanePoll, 5, 1);
    } else {
        return 2;
    }
    const Slot* const slot = tls_slot;
    if (!slot) return 3; /* the thread got no slot or no memory */
    const std::uint64_t count = slot->count.load();
    for (std::uint64_t index = 0; index < count; ++index) {
        const Event& record = slot->events[index & (kCapacity - 1)];
        std::printf("%u %u %u\n", record.code & 0xFFu, (record.code >> 8) & 0xFFu,
                    (record.code >> 16) & 0xFFu);
    }
    return 0;
}
