#!/usr/bin/env python3
"""The 2026 Steam Controller as the pad of port 0 (libs/input/pad_steam_controller.h).

1. The parser and the production cellPad.c run on a fake XInput layer (the
   harness of check_pad_xinput_backoff.py): each button, both triggers, both
   sticks, the three state reports, short and other reports, the messages of
   the puck, a second pad on XInput, another program in front, a disconnect.
2. Each mutant of the parser and of the mapping fails.
3. On Windows the reader of the device compiles, links, starts and ends with
   the process, with and without a controller.

Run: python scripts/check_pad_steam_controller.py
With --live the reader shows the connected controller for ten seconds.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import check_pad_xinput_backoff as base

INPUT = base.VENDOR / "libs/input"

MAIN = r'''
static int g_front;
static HWND steam_GetForegroundWindow(void) { return g_front ? (HWND)&g_front : NULL; }

/* A report as the controller sends it: id, number, buttons, triggers, sticks. */
static unsigned make(unsigned char* r, unsigned char id, unsigned buttons, const int* axis) {
    memset(r, 0x5A, 54);
    r[0] = id; r[1] = 0xF7;
    for (int i = 0; i < 4; i++) r[2 + i] = (unsigned char)(buttons >> (8 * i));
    for (int i = 0; i < 6; i++) {
        r[6 + 2 * i] = (unsigned char)((unsigned)axis[i] & 0xFF);
        r[7 + 2 * i] = (unsigned char)((unsigned)axis[i] >> 8 & 0xFF);
    }
    return 54;
}

static int show(unsigned buttons, int l2, int r2, int lx, int ly, int rx, int ry) {
    unsigned char r[64];
    const int axis[6] = { l2, r2, lx, ly, rx, ry };
    unsigned n = make(r, 0x42, buttons, axis);
    int kind = pad_steam_parse(r, n, &g_steam);
    g_now_ms += 4;
    pad_poll_backend();
    return kind;
}

int main(void) {
    static const struct { unsigned bit; u16 pad; } buttons[] = {
        { 1u << 0,  CELL_PAD_CTRL_CROSS },  { 1u << 1,  CELL_PAD_CTRL_CIRCLE },
        { 1u << 2,  CELL_PAD_CTRL_SQUARE }, { 1u << 3,  CELL_PAD_CTRL_TRIANGLE },
        { 1u << 5,  CELL_PAD_CTRL_R3 },     { 1u << 6,  CELL_PAD_CTRL_START },
        { 1u << 9,  CELL_PAD_CTRL_R1 },     { 1u << 10, CELL_PAD_CTRL_DOWN },
        { 1u << 11, CELL_PAD_CTRL_RIGHT },  { 1u << 12, CELL_PAD_CTRL_LEFT },
        { 1u << 13, CELL_PAD_CTRL_UP },     { 1u << 14, CELL_PAD_CTRL_SELECT },
        { 1u << 15, CELL_PAD_CTRL_L3 },     { 1u << 19, CELL_PAD_CTRL_L1 },
    };
    PadHostState* p = &s_host_state[0];
    PadSteamState s;
    unsigned char r[64];
    const int axis[6] = { 1, 2, -3, 4, -5, 32767 };

    CHECK(sizeof(pad_vendor_hook_sink) != 0);
    /* The parser. */
    static const unsigned char states[] = { 0x42, 0x45, 0x47 };
    for (unsigned i = 0; i < 3; i++) {
        unsigned n = make(r, states[i], 0x89ABCDEFu, axis);
        memset(&s, 0, sizeof s);
        CHECK(pad_steam_parse(r, n, &s) == PAD_STEAM_STATE);
        CHECK(s.buttons == 0x89ABCDEFu && s.l2 == 1 && s.r2 == 2 && s.lx == -3 && s.ly == 4 && s.rx == -5 && s.ry == 32767);
        CHECK(pad_steam_parse(r, 18, &s) == PAD_STEAM_STATE);
        CHECK(pad_steam_parse(r, 17, &s) == PAD_STEAM_OTHER);
        CHECK(pad_steam_parse(r, 0, &s) == PAD_STEAM_OTHER);
    }
    make(r, 0x43, 0, axis);                 /* the battery */
    CHECK(pad_steam_parse(r, 54, &s) == PAD_STEAM_OTHER);
    make(r, 0x7B, 0, axis);                 /* seen on a puck, not known */
    CHECK(pad_steam_parse(r, 54, &s) == PAD_STEAM_OTHER);
    for (int i = 0; i < 2; i++) {
        r[0] = i ? 0x79 : 0x46;
        r[1] = 1; CHECK(pad_steam_parse(r, 2, &s) == PAD_STEAM_DISCONNECT);
        r[1] = 2; CHECK(pad_steam_parse(r, 2, &s) == PAD_STEAM_CONNECT);
        r[1] = 3; CHECK(pad_steam_parse(r, 2, &s) == PAD_STEAM_OTHER);
        CHECK(pad_steam_parse(r, 1, &s) == PAD_STEAM_OTHER);
    }

    /* The pad: the controller alone. */
    g_front = 1;
    CHECK(cellPadInit(7) == CELL_OK);
    CHECK(g_steam_started == 1);
    g_steam_connected = 1;
    CHECK(show(0, 0, 0, 0, 0, 0, 0) == PAD_STEAM_STATE);
    CHECK(p->connected == 1 && s_host_state[1].connected == 0);
    CHECK(p->buttons == 0 && p->analog_lx == 128 && p->analog_ly == 128 && p->analog_rx == 128 && p->analog_ry == 128);
    CHECK(p->trigger_l2 == 0 && p->trigger_r2 == 0);
    for (unsigned i = 0; i < sizeof buttons / sizeof buttons[0]; i++) {
        show(buttons[i].bit, 0, 0, 0, 0, 0, 0);
        CHECK(p->buttons == buttons[i].pad);
    }
    show(~0u, 0, 0, 0, 0, 0, 0);            /* touch, grips, paddles add nothing */
    unsigned all = 0;
    for (unsigned i = 0; i < sizeof buttons / sizeof buttons[0]; i++) all |= buttons[i].pad;
    CHECK(p->buttons == all);
    CHECK(p->press_cross == 255 && p->press_l1 == 255);
    show(0, 32767, 0, 0, 0, 0, 0);
    CHECK(p->trigger_l2 == 255 && p->trigger_r2 == 0 && p->buttons == CELL_PAD_CTRL_L2);
    show(0, 0, 16384, 0, 0, 0, 0);
    CHECK(p->trigger_l2 == 0 && p->trigger_r2 == 128 && p->buttons == CELL_PAD_CTRL_R2);
    show(0, -5, -5, 0, 0, 0, 0);
    CHECK(p->trigger_l2 == 0 && p->trigger_r2 == 0 && p->buttons == 0);
    show(0, 0, 0, 32767, 0, 0, 0);
    CHECK(p->analog_lx == 255 && p->analog_ly == 128 && p->analog_rx == 128 && p->analog_ry == 128);
    show(0, 0, 0, 0, 32767, 0, 0);          /* up is 0 on the PS3 */
    CHECK(p->analog_lx == 128 && p->analog_ly == 1 && p->analog_rx == 128 && p->analog_ry == 128);
    show(0, 0, 0, 0, 0, -32767, 0);
    CHECK(p->analog_lx == 128 && p->analog_ly == 128 && p->analog_rx == 1 && p->analog_ry == 128);
    show(0, 0, 0, 0, 0, 0, -32767);
    CHECK(p->analog_lx == 128 && p->analog_ly == 128 && p->analog_rx == 128 && p->analog_ry == 255);

    /* Another program is in front: the pad is there and at rest. */
    g_front = 0;
    show(1, 32767, 32767, 32767, 0, 0, 0);
    CHECK(p->connected == 1 && p->buttons == 0 && p->analog_lx == 128 && p->trigger_r2 == 0);
    g_front = 1;

    /* With a pad on XInput: both play port 0. */
    g_connected[0] = 1;
    g_buttons[0] = XINPUT_GAMEPAD_B;
    g_now_ms += 1000;
    g_pad = (XINPUT_GAMEPAD){ 0, 200, 0, -20000, 0, 0, 30000 };
    show(1, 6400, 6400, 12000, -32767, 0, -9000);
    CHECK(s_xinput_connected[0] == 1);
    CHECK(p->buttons == (CELL_PAD_CTRL_CROSS | CELL_PAD_CTRL_CIRCLE | CELL_PAD_CTRL_L2 | CELL_PAD_CTRL_R2));
    CHECK(p->trigger_l2 == 200 && p->trigger_r2 == 50);
    CHECK(p->analog_lx < 80 && p->analog_ly == 255 && p->analog_rx == 128 && p->analog_ry < 20);
    g_steam_connected = 0;                  /* the other pad stays */
    show(1, 0, 32767, 0, 0, 0, 0);
    CHECK(p->connected == 1 && p->trigger_r2 == 0 && p->buttons == (CELL_PAD_CTRL_CIRCLE | CELL_PAD_CTRL_L2));

    /* Both gone: port 0 falls back to the keyboard. */
    g_connected[0] = 0;
    show(1, 0, 32767, 0, 0, 0, 0);
    CHECK(p->buttons == 0 && p->trigger_r2 == 0);
    printf("PASS pad Steam Controller\n");
    return 0;
}
'''

HEADER_MUTANTS = {
    "buttons one byte late": ("(uint32_t)report[2] | (uint32_t)report[3] << 8", "(uint32_t)report[3] | (uint32_t)report[2] << 8"),
    "axes at the wrong place": ("report[6 + i * 2]", "report[8 + i * 2]"),
    "short report taken": ("if (bytes < PAD_STEAM_STATE_BYTES)", "if (bytes < 2)"),
    "no Bluetooth state": ("case 0x42: case 0x45: case 0x47:", "case 0x42: case 0x47:"),
    "no disconnect of the puck": ("report[1] == 1 ? PAD_STEAM_DISCONNECT", "report[1] == 9 ? PAD_STEAM_DISCONNECT"),
    "start and back swapped": ("#define PAD_STEAM_START   0x00000040u", "#define PAD_STEAM_START   0x00004000u"),
    "sticks swapped": ("out->lx = axis[2]; out->ly = axis[3];", "out->lx = axis[4]; out->ly = axis[5];"),
}
SOURCE_MUTANTS = {
    "not started": ("    pad_steam_start();\n", ""),
    "every port": ("if (i == 0) have = pad_add_steam_controller", "have = pad_add_steam_controller"),
    "not in front": ("    if (!pad_host_window_focused()) return 1;\n", ""),
    "replaces the other pad": ("    if (!have) memset(gp, 0, sizeof(*gp));", "    memset(gp, 0, sizeof(*gp));"),
    "nearer stick": (">= abs((int)b) ? a : b", ">= abs((int)b) ? b : a"),
    "trigger of the other pad lost": ("if (l2 > gp->bLeftTrigger)  gp", "gp"),
    "negative trigger": ("steam.r2 > 0 ? steam.r2 >> 7 : 0", "steam.r2 >> 7"),
    "cross and circle swapped": ("{ PAD_STEAM_A,    XINPUT_GAMEPAD_A }", "{ PAD_STEAM_A,    XINPUT_GAMEPAD_B }"),
    "always connected": ("    if (!pad_steam_read(&steam)) return have;", "    pad_steam_read(&steam);"),
}

LIVE = r'''
#include "pad_steam_controller.h"
#include <stdio.h>
#include <windows.h>
int main(int argc, char** argv) {
    PadSteamState s;
    int there;
    (void)argv;
    pad_steam_start();
    pad_steam_start();
    for (int i = 0; argc > 1 && i < 100; i++) {
        Sleep(100);
        there = pad_steam_read(&s);
        printf("%d %08x %d %d  %d %d  %d %d\n", there, s.buttons, s.l2, s.r2, s.lx, s.ly, s.rx, s.ry);
    }
    Sleep(700);
    there = pad_steam_read(&s);
    printf("connected=%d buttons=%08x l2=%d r2=%d left=%d,%d right=%d,%d\n", there, s.buttons, s.l2, s.r2, s.lx, s.ly, s.rx, s.ry);
    return 0;
}
'''


def harness():
    head, _, _ = base.HARNESS.partition("int main(void) {")
    for before, after in (
            ("    st->Gamepad.wButtons = g_buttons[idx];\n", "    st->Gamepad = g_pad;\n    st->Gamepad.wButtons = g_buttons[idx];\n"),
            ("static uint64_t g_now_ms = 1000;\n", "static uint64_t g_now_ms = 1000;\nstatic XINPUT_GAMEPAD g_pad;\n"
             "static HWND steam_GetForegroundWindow(void);\n"),
            ("#define GetForegroundWindow fake_GetForegroundWindow\n",
             "#define GetForegroundWindow steam_GetForegroundWindow\n"
             "static HWND (*const g_unused_front)(void) = fake_GetForegroundWindow;\n")):
        assert head.count(before) == 1, before
        head = head.replace(before, after)
    return head + MAIN.replace("    CHECK(sizeof(pad_vendor_hook_sink) != 0);", "    CHECK(sizeof(pad_vendor_hook_sink) != 0 && g_unused_front != NULL);")


def main():
    compiler = base.find_compiler()
    if not compiler:
        print("SKIP: no C compiler found", file=sys.stderr)
        return 0
    source = (INPUT / "cellPad.c").read_text(encoding="utf-8")
    header = (INPUT / "pad_steam_controller.h").read_text(encoding="utf-8")
    text = harness()
    result = base.run_harness(compiler, source, text, header=header)
    if result:
        return result
    for mutants, target in ((HEADER_MUTANTS, header), (SOURCE_MUTANTS, source)):
        for name, (before, after) in mutants.items():
            assert target.count(before) == 1, f"mutant {name}: {target.count(before)} places"
            changed = target.replace(before, after)
            pair = (source, changed) if target is header else (changed, header)
            if not base.run_harness(compiler, pair[0], text, quiet=True, header=pair[1]):
                print(f"FAIL: mutant survived: {name}", file=sys.stderr)
                return 1
    live = "not on this host"
    if os.name == "nt":
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            (td / "live.c").write_text(LIVE, encoding="utf-8")
            exe = td / "live.exe"
            files = [str(td / "live.c"), str(INPUT / "pad_steam_controller.c")]
            if Path(compiler).name.lower().startswith("clang-cl"):
                command = [compiler, "/nologo", "/O2", "/W4", "/WX", "/D_CRT_SECURE_NO_WARNINGS", "/I" + str(INPUT), *files, "/Fo" + str(td) + os.sep,
                           "/Fe" + str(exe), "hid.lib", "setupapi.lib", "user32.lib"]
            else:
                command = [compiler, "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-unknown-pragmas", "-D_CRT_SECURE_NO_WARNINGS", "-I" + str(INPUT), *files,
                           "-o", str(exe), "-lhid", "-lsetupapi", "-luser32"]
            built = subprocess.run(command, capture_output=True, text=True, cwd=td)
            if built.returncode:
                print(built.stdout + built.stderr, file=sys.stderr)
                return built.returncode
            if "--live" in sys.argv:
                return subprocess.run([str(exe), "live"]).returncode
            for value in (None, "0"):
                environment = {k: v for k, v in os.environ.items() if k != "PAD_STEAM_CONTROLLER"}
                if value:
                    environment["PAD_STEAM_CONTROLLER"] = value
                ran = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30, env=environment)
                assert ran.returncode == 0 and "connected=" in ran.stdout, ran
                assert value is None or "connected=0 " in ran.stdout, ran.stdout
        live = "built and ran"
    print(f"PASS: {len(HEADER_MUTANTS) + len(SOURCE_MUTANTS)} mutants fail; device reader: {live}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
