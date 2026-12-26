// Binary job trace without queue call observation. The build option --job-trace
// binds the AddJob contract only; the reset and init contracts stay unbound, so
// this unit defines the AddJob hook and no lifecycle observer.
#include "ppu_recomp.h"
#include "job_trace.h"

void game_original_add_job(ppu_context*);

void motorstorm_observe_add_job(ppu_context* ctx) {
    // r3 is the job list (AddJob writes its head at +4) and r5 is the payload that
    // AddJob stores in the head slot: lifted func_00C5C6A0.
    motorstorm::job_trace_event(motorstorm::job_trace::kAddJob, static_cast<std::uint32_t>(ctx->gpr[5]));
    game_original_add_job(ctx);
}
