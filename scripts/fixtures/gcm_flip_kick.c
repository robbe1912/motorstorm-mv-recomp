/* Game-free fixture for GCM_FLIP_KICK in the vendored cellGcmSys.c. It takes
 * the host stubs from the flip fixture. argv[1] = on | off, the state of the
 * switch, which is read once. Prints PASS or "FAIL <check>". */
#define main flip_fixture_main
#include "gcm_flip_prompt.c"
#undef main

#define KICKED(ms) (WaitForSingleObject((HANDLE)cellGcm_fifo_kick_event(), (ms)) == WAIT_OBJECT_0)
static atomic_int walker_kicked;
/* The present thread: it looks for the signal while the title waits, and then
 * takes the flip, which ends the wait. */
static void walker(void)
{
    atomic_store(&walker_kicked, KICKED(200));
    (void)cellGcm_take_flip_pending_synced();
}

int main(int argc, char** argv)
{
    CHECK(argc == 2, "usage");
    const int on = !strcmp(argv[1], "on");
#ifdef _WIN32
    vm_base = VirtualAlloc(NULL, 1ull << 32, MEM_RESERVE, PAGE_NOACCESS);
    CHECK(vm_base != NULL, "vm reservation");
    CHECK(VirtualAlloc(vm_base + VM_HLE_INJECT_BASE, 0x10000, MEM_COMMIT, PAGE_READWRITE), "GCM control");
#else
    fixture_waiter = pthread_self();
    vm_base = mmap(NULL, 1ull << 32, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    CHECK(vm_base != MAP_FAILED, "vm reservation");
#endif
    (void)cellGcm_fifo_kick_event();
    s_display_buffer_set[0] = 1;

    s_flip_status = CELL_GCM_FLIP_STATUS_DONE;
    cellGcmSetWaitFlip();
    CHECK(!KICKED(0), "a wait without a flip signals nothing");

    for (int round = 0; round < 3; round++) {
        CHECK(gcm_flip_request(0, 0) == CELL_OK, "direct flip accepted");
        CHECK(!KICKED(0), "the request alone signals nothing");
        fixture_thread present = start_thread(walker);
        cellGcmSetWaitFlip();
        join_thread(present);
        CHECK(atomic_load(&walker_kicked) == on, "the wait wakes the present thread");
        CHECK(!KICKED(0), "one wait is one signal");
        CHECK(cellGcmGetFlipStatus() == CELL_GCM_FLIP_STATUS_DONE, "the take ends the wait");
    }
    printf("PASS switch=%s\n", argv[1]);
    return 0;
}
