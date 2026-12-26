/* Game-free fixture for GCM_PUT_KICK in the vendored cellGcmSys.c. It takes the
 * host stubs from the flip fixture. argv[1] = on | off, the state of the
 * switch, which is read once. Prints PASS or "FAIL <check>". */
#define main flip_fixture_main
#include "gcm_flip_prompt.c"
#undef main

#define KICKED() (WaitForSingleObject((HANDLE)cellGcm_fifo_kick_event(), 0) == WAIT_OBJECT_0)
static void at(u32 get, u32 put) { s_fifo_getoff = get; vm_write32(GCM_CONTROL_GUEST_ADDR + 0, put); }

int main(int argc, char** argv)
{
    CHECK(argc == 2, "usage");
    const int on = !strcmp(argv[1], "on");
#ifdef _WIN32
    vm_base = VirtualAlloc(NULL, 1ull << 32, MEM_RESERVE, PAGE_NOACCESS);
    CHECK(vm_base != NULL, "vm reservation");
    CHECK(VirtualAlloc(vm_base + VM_HLE_INJECT_BASE, 0x10000, MEM_COMMIT, PAGE_READWRITE), "GCM control");
#else
    vm_base = mmap(NULL, 1ull << 32, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    CHECK(vm_base != MAP_FAILED, "vm reservation");
#endif

    cellGcm_put_kick();                              /* no event yet */
    (void)cellGcm_fifo_kick_event();
    CHECK(!KICKED(), "no signal before a submit");
    cellGcm_put_kick();
    CHECK(KICKED() == on, "a submit wakes the walker");
    CHECK(!KICKED(), "one submit is one signal");

    s_flip_hold = 0; s_flip_pending = 0;
    at(0x1000, 0x1000);
    CHECK(!cellGcm_fifo_ready(), "a dry FIFO sleeps");
    at(0x1000, 0x2000);
    CHECK(cellGcm_fifo_ready() == on, "queued commands do not sleep");
    CHECK(!cellGcm_fifo_ready(), "a walker that stands still sleeps");
    at(0x1400, 0x2000);
    CHECK(cellGcm_fifo_ready() == on, "a walker that moved does not sleep");
    at(0x2000, 0x2000);
    CHECK(!cellGcm_fifo_ready(), "a dry FIFO sleeps again");
    at(0x1400, 0x2000);
    CHECK(cellGcm_fifo_ready() == on, "the same place in a later round does not sleep");

    at(0x1800, 0x2000);
    s_flip_hold = 1; s_flip_pending = 1;
    CHECK(!cellGcm_fifo_ready(), "a held flip sleeps");
    s_flip_pending = 0;
    CHECK(cellGcm_fifo_ready() == on, "after the take the next frame starts at once");
    printf("PASS switch=%s\n", argv[1]);
    return 0;
}
