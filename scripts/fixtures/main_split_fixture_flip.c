/* The flip wait mark of cellGcmSys.c (cellGcmSetWaitFlip), compiled as C.
 * The check links this file with main_split_fixture.cpp: the two translation
 * units must share one state object.
 *
 * The body is the tail of cellGcmSetWaitFlip with names of this file. The two
 * marks are the lines of the host file, under the compile definition
 * MOTORSTORM_MAIN_SPLIT. Without it the unit builds and counts no flip. */
#define MOTORSTORM_MAIN_SPLIT_FIXTURE
#include "main_split.h"

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
/* The wait between the two marks. The fixture sets the clock in it. */
void fixture_flip_wait(void);
/* The address of the state object of this translation unit. */
uintptr_t fixture_state_address(void);
#ifdef __cplusplus
}
#endif

/* The three words of the tail of cellGcmSetWaitFlip. */
static unsigned s_flip_wait_gen, generation, s_flip_status, s_flip_lock;
#define CELL_GCM_FLIP_STATUS_DONE 1u
#define ReleaseSRWLockExclusive(lock) ((void)(lock))

/* cellGcmSetWaitFlip: the marks of the host file. */
void fixture_flip(void) {
#ifdef MOTORSTORM_MAIN_SPLIT
    main_split_enter(MS_SPLIT_FLIP);   /* MS_MAIN_SPLIT=1: the wait for the flip */
#endif
    fixture_flip_wait();
    if (s_flip_wait_gen == generation) s_flip_status = CELL_GCM_FLIP_STATUS_DONE;
    ReleaseSRWLockExclusive(&s_flip_lock);
#ifdef MOTORSTORM_MAIN_SPLIT
    main_split_leave();
#endif
}

uintptr_t fixture_state_address(void) {
    return (uintptr_t)(void*)&g_main_split;
}
