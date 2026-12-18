/* Admission of the SPU context for the native PCM cubic form.
   check_pcm_cubic.py copies this file and replaces the marker line with the
   first lines of prepare() in src/motorstorm/pcm_cubic_adapter.cpp. The
   marker line is the only part that does not compile. */
#include "spu_context.h"

#include <cstdio>
#include <cstring>

struct Prepared;

namespace {
/* The adapter reads its policy first. The fixture admits on the CPU. */
struct PolicyStub { bool cpu = true; };
PolicyStub policy_storage;
const PolicyStub& policy() { return policy_storage; }

/*@admission@*/
}

int main(int argc, char** argv) {
    static spu_context ctx;
    static unsigned char prepared_storage = 0;
    Prepared& prepared = *reinterpret_cast<Prepared*>(&prepared_storage);
    spu_context_init(&ctx, 1);
    const char* name = argc > 1 ? argv[1] : "";
    if (!std::strcmp(name, "null")) {
        const char* reason = admission(nullptr, prepared);
        std::printf("%s\n", reason ? reason : "admitted");
        return 0;
    }
    if (!std::strcmp(name, "ls")) ctx.ls = ctx.ls_store + 16;
    else if (!std::strcmp(name, "stopped-by-stop")) ctx.status = SPU_STATUS_STOPPED_BY_STOP;
    else if (!std::strcmp(name, "stopped-by-halt")) ctx.status = SPU_STATUS_STOPPED_BY_HALT;
    else if (!std::strcmp(name, "waiting-channel")) ctx.status = SPU_STATUS_WAITING_CHANNEL;
    else if (!std::strcmp(name, "running")) ctx.status = SPU_STATUS_RUNNING;
    /* "stopped" keeps the status of spu_context_init. */
    const char* reason = admission(&ctx, prepared);
    std::printf("%s\n", reason ? reason : "admitted");
    return 0;
}
