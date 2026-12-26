#include "ppu_recomp.h"

void game_original_frame_submit(ppu_context*);
extern "C" void cellGcm_put_kick(void);

// 0xC8F9F0 links the command buffer of the finished frame into the ring and
// stores `put`, once per frame. The FIFO walker sleeps in slices of 1 ms, so
// without a signal it sees that store up to 1 ms late.
void motorstorm_frame_submit(ppu_context* context) {
    game_original_frame_submit(context);
    cellGcm_put_kick();
}
