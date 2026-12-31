/*
 * ps3recomp - the 2026 Steam Controller as a host pad, without Steam Input
 *
 * The controller is not an XInput device. It sends its state in its own HID
 * reports, over USB, Bluetooth or its wireless puck. Steam turns them into an
 * XInput pad only for a game that Steam starts. pad_steam_controller.c reads
 * the reports on Windows; this header holds the layout and the parser.
 *
 * The report layout, the product ids and the lizard mode setting come from SDL
 * (src/joystick/hidapi/SDL_hidapi_steam_triton.c and steam/controller_*.h).
 * This is an altered version: only the buttons, the sticks and the triggers,
 * in new code. The notice of SDL:
 *
 *   Simple DirectMedia Layer
 *   Copyright (C) 1997-2026 Sam Lantinga <slouken@libsdl.org>
 *   Copyright (C) 2020-2021 Valve Corporation
 *
 *   This software is provided 'as-is', without any express or implied
 *   warranty.  In no event will the authors be held liable for any damages
 *   arising from the use of this software.
 *
 *   Permission is granted to anyone to use this software for any purpose,
 *   including commercial applications, and to alter it and redistribute it
 *   freely, subject to the following restrictions:
 *
 *   1. The origin of this software must not be misrepresented; you must not
 *      claim that you wrote the original software. If you use this software
 *      in a product, an acknowledgment in the product documentation would be
 *      appreciated but is not required.
 *   2. Altered source versions must be plainly marked as such, and must not be
 *      misrepresented as being the original software.
 *   3. This notice may not be removed or altered from any source distribution.
 */
#ifndef PS3RECOMP_PAD_STEAM_CONTROLLER_H
#define PS3RECOMP_PAD_STEAM_CONTROLLER_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* The buttons that a PS3 pad has too. START is the small button on the right
 * (SDL: VIEW), BACK the one on the left (SDL: MENU). */
#define PAD_STEAM_A       0x00000001u
#define PAD_STEAM_B       0x00000002u
#define PAD_STEAM_X       0x00000004u
#define PAD_STEAM_Y       0x00000008u
#define PAD_STEAM_R3      0x00000020u
#define PAD_STEAM_START   0x00000040u
#define PAD_STEAM_R1      0x00000200u
#define PAD_STEAM_DOWN    0x00000400u
#define PAD_STEAM_RIGHT   0x00000800u
#define PAD_STEAM_LEFT    0x00001000u
#define PAD_STEAM_UP      0x00002000u
#define PAD_STEAM_BACK    0x00004000u
#define PAD_STEAM_L3      0x00008000u
#define PAD_STEAM_L1      0x00080000u

typedef struct {
    uint32_t buttons;       /* PAD_STEAM_*, and bits without a name here */
    int16_t  l2, r2;        /* 0 .. 32767 */
    int16_t  lx, ly;        /* -32767 .. 32767, right and up are positive */
    int16_t  rx, ry;
} PadSteamState;

enum {
    PAD_STEAM_OTHER = 0,    /* battery, a report without a use, a short one */
    PAD_STEAM_STATE,        /* `out` has the new state */
    PAD_STEAM_CONNECT,      /* the puck: a controller is there */
    PAD_STEAM_DISCONNECT    /* the puck: it is gone */
};

/* One input report. Byte 0 is its id. The three state reports differ behind
 * the sticks only: id, sequence number, buttons, triggers, sticks. */
#define PAD_STEAM_STATE_BYTES 18u
static inline int pad_steam_parse(const unsigned char* report, unsigned bytes, PadSteamState* out)
{
    if (!bytes) return PAD_STEAM_OTHER;
    switch (report[0]) {
    case 0x42: case 0x45: case 0x47: {
        int16_t axis[6];
        if (bytes < PAD_STEAM_STATE_BYTES) return PAD_STEAM_OTHER;
        for (unsigned i = 0; i < 6; i++)
            axis[i] = (int16_t)(uint16_t)(report[6 + i * 2] | report[7 + i * 2] << 8);
        out->buttons = (uint32_t)report[2] | (uint32_t)report[3] << 8 |
                       (uint32_t)report[4] << 16 | (uint32_t)report[5] << 24;
        out->l2 = axis[0]; out->r2 = axis[1];
        out->lx = axis[2]; out->ly = axis[3];
        out->rx = axis[4]; out->ry = axis[5];
        return PAD_STEAM_STATE;
    }
    case 0x46: case 0x79:
        if (bytes < 2) return PAD_STEAM_OTHER;
        return report[1] == 1 ? PAD_STEAM_DISCONNECT : report[1] == 2 ? PAD_STEAM_CONNECT : PAD_STEAM_OTHER;
    default:
        return PAD_STEAM_OTHER;
    }
}

/* Starts the reader thread, once per process. PAD_STEAM_CONTROLLER=0 turns it
 * off. Without effect on another host than Windows. */
void pad_steam_start(void);

/* 1 and the newest state while a controller is connected, else 0. */
int pad_steam_read(PadSteamState* out);

#ifdef __cplusplus
}
#endif

#endif
