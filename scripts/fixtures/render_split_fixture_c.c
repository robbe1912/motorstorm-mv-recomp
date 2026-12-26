/* MS_RENDER_SPLIT: a C unit with the state of the parts.
 *
 * render_split_fixture.cpp links it: the C linkage of the part functions and
 * one state object for a C unit and a C++ unit. The C sites of cellGcmSys.c
 * use the same two calls.
 *
 * The check compiles it once more with RENDER_SPLIT_REAL_CLOCK: the header
 * with the clocks of the host, in C11.
 */
#ifndef RENDER_SPLIT_REAL_CLOCK
#define MOTORSTORM_MAIN_SPLIT_FIXTURE
#endif
#include "main_split.h"

int render_split_c_part(int part)
{
    const int token = main_split_part_enter(part);
    main_split_part_leave(token);
    return token;
}
