/* Runtime functions that the scene of rsx_strip_native_gpu.c links against.
 * No draw of the scene depends on their results. */
#include <stdint.h>
#include <stddef.h>

uint32_t ppu_hle_inject_base;
void* cellGcm_fifo_kick_event(void) { return NULL; }
unsigned cellGcm_flip_request_count(void) { return 0; }
void cellGcm_set_drain_boundary(void* fn, void* ctx) { (void)fn; (void)ctx; }
int cellGcm_with_fifo_boundary(int (*fn)(void*), void* ctx) { return fn ? fn(ctx) : 0; }
void ps3_ms(const char* name) { (void)name; }
void rsx_capture_pad_configure(unsigned mask) { (void)mask; }
unsigned rsx_capture_pad_take(void) { return 0; }
uint32_t rsx_find_vram_upload(uint32_t offset) { (void)offset; return 0; }
void rsx_reset_upload_claims(void) {}
void rsx_fps_stats_on_present(void) {}
int vm_clean_since(uint32_t ea, uint32_t len, uint64_t epoch) { (void)ea; (void)len; (void)epoch; return 1; }
uint64_t vm_watch(uint32_t ea, uint32_t len) { (void)ea; (void)len; return 1; }
int vm_watch_enable(void) { return 1; }
void vm_watch_stats(void* out) { (void)out; }
int vm_read_sync_mark_edge(unsigned page) { (void)page; return 0; }
int vm_read_sync_mark_range(uint32_t address, uint64_t bytes) { (void)address; (void)bytes; return 0; }
void vm_read_sync_set_handler(void* handler, void* opaque) { (void)handler; (void)opaque; }
void vm_read_snapshot_set_handler(void* handler, void* opaque) { (void)handler; (void)opaque; }
void vm_memory_given_set_handler(void* handler, void* opaque) { (void)handler; (void)opaque; }
void vm_read_sync_unmark_range(unsigned first_page, unsigned last_page) { (void)first_page; (void)last_page; }
volatile unsigned char vm_read_sync_pages[1u << 20];   /* no page has a mark */
void vm_write_sync_set_handler(void* handler, void* opaque) { (void)handler; (void)opaque; }
void vm_write32(uint64_t address, uint32_t value) { (void)address; (void)value; }
