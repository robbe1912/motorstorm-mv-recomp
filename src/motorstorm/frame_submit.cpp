#include "ppu_recomp.h"

void game_original_frame_submit(ppu_context*);
extern "C" void cellGcm_put_kick(void);
#ifdef MOTORSTORM_LIST_WORKER
void list_worker_join();
#endif

// 0xC8F9F0 links the command buffer of the finished frame into the ring and
// stores `put`, once per frame. The FIFO walker sleeps in slices of 1 ms, so
// without a signal it sees that store up to 1 ms late.
void motorstorm_frame_submit(ppu_context* context) {
#ifdef MOTORSTORM_LIST_WORKER
    list_worker_join(); // the frame's object lists on the helper threads (list_worker.cpp)
#endif
    game_original_frame_submit(context);
    cellGcm_put_kick();
}
