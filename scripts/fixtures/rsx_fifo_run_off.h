/* RSX_FIFO_RUN=0 for fixtures that build cellGcmSys.c without rsx_commands.c:
 * the drain reads packet by packet. */
#include "rsx_fifo_block.h"
u32 g_rsx_transfer_generation;
int rsx_fifo_run_on(void) { return 0; }
u32 rsx_fifo_run(rsx_state* state, const unsigned char* p, u32 off, u32 end, u32 put, int* budget, u32* getoff)
{ (void)state; (void)p; (void)end; (void)put; (void)budget; (void)getoff; return off; }
void rsx_fifo_run_forget(u32 method, u32 words) { (void)method; (void)words; }
void rsx_fifo_run_reset(int flip) { (void)flip; }
