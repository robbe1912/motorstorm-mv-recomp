#!/usr/bin/env python3
"""The dead zones of the two sticks (libs/input/cellPad.c): PAD_DEADZONE_LEFT, PAD_DEADZONE_RIGHT and the call of the menu.

The production cellPad.c runs on a fake XInput layer (the harness of check_pad_xinput_backoff.py): no setting, each
percentage for each stick by environment and by the menu, values beyond 0 and 100, the whole way of a stick. Each
mutant fails.
"""
import sys

import check_pad_xinput_backoff as base

MAIN = r'''
#include <stdlib.h>
static void setting(const char* name, const char* value) {
    static char text[8][64];
    static int n;
    char* const line = text[n++ % 8];
    snprintf(line, sizeof text[0], "%s=%s", name, value);
#ifdef _MSC_VER
    _putenv(line);
#else
    putenv(line);
#endif
}
static void move(int lx, int ly, int rx, int ry) {
    g_pad.sThumbLX = (SHORT)lx; g_pad.sThumbLY = (SHORT)ly;
    g_pad.sThumbRX = (SHORT)rx; g_pad.sThumbRY = (SHORT)ry;
    g_now_ms += 4;
    pad_poll_backend();
}
/* All four axes show this place of the sticks; the pad counts y from the top. */
static int shows(int left, int right) {
    const PadHostState* s = &s_host_state[0];
    return s->analog_lx == left && s->analog_ly == (left == 128 ? 128 : 256 - left) &&
           s->analog_rx == right && s->analog_ry == (right == 128 ? 128 : 256 - right);
}
/* The last value in the middle, and the first one beside it. */
static int edge(int right, int percent) {
    const int from = percent * 32767 / 100;
    for (int side = -1; side <= 1; side += 2) {
        int last = -1;
        move(side * from, side * from, side * from, side * from);
        CHECK((right ? s_host_state[0].analog_rx : s_host_state[0].analog_lx) == 128);
        CHECK((right ? s_host_state[0].analog_ry : s_host_state[0].analog_ly) == 128);
        for (int i = 0; i <= 64 && percent < 100; i++) {          /* from the edge to the end: further with each step */
            const int at = side * (from + (32767 - from) * i / 64);
            move(at, at, at, at);
            const int x = right ? s_host_state[0].analog_rx : s_host_state[0].analog_lx;
            const int y = right ? s_host_state[0].analog_ry : s_host_state[0].analog_ly;
            const int way = side * (x - 128);
            CHECK(way >= last && way >= 127 * i / 64 - 1 && way <= 127 * i / 64 + 1 && y == 256 - x);
            last = way;
        }
        CHECK(last == (percent == 100 ? -1 : 127));
    }
    return 0;
}

int main(void) {
    CHECK(sizeof(pad_vendor_hook_sink) != 0);
    g_connected[0] = 1;
    CHECK(cellPadInit(7) == CELL_OK);

    /* 1. No setting: the 7849 of XInput for both. */
    move(7849, 7849, -7849, -7849);
    CHECK(shows(128, 128));
    move(8300, 8300, -8300, -8300);
    CHECK(shows(130, 126));
    move(32767, 32767, -32768, -32768);
    CHECK(shows(255, 1));

    /* 2. From the environment, once. */
    setting("PAD_DEADZONE_LEFT", "50");
    setting("PAD_DEADZONE_RIGHT", "0");
    move(10000, 10000, 10000, 10000);
    CHECK(s_host_state[0].analog_lx == 138);     /* the setting came too late */
    s_stick_deadzone[0] = s_stick_deadzone[1] = -1;
    move(10000, 10000, 10000, 10000);
    CHECK(shows(128, 166));
    setting("PAD_DEADZONE_LEFT", "");            /* empty: as without it */
    s_stick_deadzone[0] = -1;
    move(10000, 10000, 10000, 10000);
    CHECK(shows(138, 166));

    /* 3. The menu: each step, one stick at a time. */
    for (int right = 0; right < 2; right++)
        for (int percent = 0; percent <= 100; percent += 5) {
            cellPad_set_stick_deadzone(!right, 100);
            cellPad_set_stick_deadzone(right, percent);
            if (edge(right, percent)) return 1;
            move(32767, -32768, 32767, -32768);
            CHECK((right ? s_host_state[0].analog_lx : s_host_state[0].analog_rx) == 128);
            CHECK((right ? s_host_state[0].analog_ly : s_host_state[0].analog_ry) == 128);
        }

    /* 4. Nothing beyond the ends. */
    cellPad_set_stick_deadzone(0, -20);
    cellPad_set_stick_deadzone(1, 250);
    move(400, 400, -32768, -32768);
    CHECK(shows(129, 128));
    move(-32768, -32768, 32767, 32767);
    CHECK(shows(1, 128));
    puts("PASS dead zones: no setting, environment, 21 steps for each stick, both ends");
    return 0;
}
'''

MUTANTS = {
    "the other stick": ("s_stick_deadzone[right != 0] =", "s_stick_deadzone[right == 0] ="),
    "below 0": ("    if (percent < 0) percent = 0;\n", ""),
    "the end of a stick at 100": ("percent == 100 ? 32768 : ", ""),
    "other variable": ('right ? "PAD_DEADZONE_RIGHT" : "PAD_DEADZONE_LEFT"', '"PAD_DEADZONE_LEFT"'),
    "no value of its own": ("else s_stick_deadzone[right] = PAD_STICK_DEADZONE;", "else s_stick_deadzone[right] = 0;"),
    "left y": ("gp->sThumbLY, pad_stick_deadzone(0)", "gp->sThumbLY, pad_stick_deadzone(1)"),
    "right x": ("gp->sThumbRX, pad_stick_deadzone(1)", "gp->sThumbRX, pad_stick_deadzone(0)"),
    "a jump at the edge": ("(float)(raw - deadzone) /", "(float)raw /"),
}


def harness():
    head, _, _ = base.HARNESS.partition("int main(void) {")
    for before, after in (
            ("    st->Gamepad.wButtons = g_buttons[idx];\n", "    st->Gamepad = g_pad;\n    st->Gamepad.wButtons = g_buttons[idx];\n"),
            ("static uint64_t g_now_ms = 1000;\n", "static uint64_t g_now_ms = 1000;\nstatic XINPUT_GAMEPAD g_pad;\n")):
        assert head.count(before) == 1, before
        head = head.replace(before, after)
    return head + MAIN


def main():
    compiler = base.find_compiler()
    if not compiler:
        print("SKIP: no C compiler found", file=sys.stderr)
        return 0
    source = (base.VENDOR / "libs/input/cellPad.c").read_text(encoding="utf-8")
    text = harness()
    result = base.run_harness(compiler, source, text)
    if result:
        return result
    for name, (before, after) in MUTANTS.items():
        assert source.count(before) == 1, f"mutant {name}: {source.count(before)} places"
        if not base.run_harness(compiler, source.replace(before, after), text, quiet=True):
            print(f"FAIL: mutant survived: {name}", file=sys.stderr)
            return 1
    print(f"PASS: {len(MUTANTS)} mutants fail")
    return 0


if __name__ == "__main__":
    sys.exit(main())
