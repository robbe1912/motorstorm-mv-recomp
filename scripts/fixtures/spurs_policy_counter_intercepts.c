/* Compile the unchanged production intercepts and expose their static
 * interpreter entry solely to the authored concurrency fixture. */
#include "spu_context.h"
void spu_halt(spu_context*);
#include "spu_channels.c"
/* GUEST_TIME_WARP (runtime/syscalls/sys_timer.c): the fixtures run in real time. */
long long ps3_warp_qpc(long long real) { return real; }
void policy_counter_interpreted_kernel(spu_context* ctx)
{
    spu_pm_interp_trampoline(ctx);
}
