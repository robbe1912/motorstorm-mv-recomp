#!/usr/bin/env python3
"""PAD_FILE: the production cellPad.c looks at the file 20 times a second, not at every read.

Uses the fake clock and XInput layer of check_pad_xinput_backoff.py.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import check_pad_xinput_backoff as base

COUNTER = r'''
static int g_opens;
static FILE* counted_fopen(const char* path, const char* mode) { if (mode[0] == 'r') g_opens++; return fopen(path, mode); }
#define fopen counted_fopen
/* The buttons that the title reads: cellPadGetData stores them in guest memory. */
static uint32_t g_data;
static unsigned g_words[2 + CELL_PAD_MAX_CODES];
static void store16(uint32_t ea, unsigned v) { uint32_t i = (ea - g_data) / 2; if (i < sizeof g_words / sizeof g_words[0]) g_words[i] = v; }
#undef vm_write16
#define vm_write16(ea, v) store16((uint32_t)(ea), (v))
'''
MAIN = r'''
static int put(const char* text) {
#undef fopen
    FILE* f = fopen(getenv("PAD_FILE_TEST"), "wb"); if (!f) return 0;
    fputs(text, f); fclose(f); return 1;
}
static int size_of(void) {
    FILE* f = fopen(getenv("PAD_FILE_TEST"), "rb"); if (!f) return -1;
    fseek(f, 0, SEEK_END); { int n = (int)ftell(f); fclose(f); return n; }
}
static unsigned poll_buttons(void) {
    CellPadData d; memset(&d, 0, sizeof d);
    g_now_ms += 5;   /* each read gets a fresh report (PAD_POLL_INTERVAL_MS is 4) */
    g_data = (uint32_t)(uintptr_t)&d;
    if (cellPadGetData(0, &d) != CELL_OK) return 0xFFFFFFFFu;
    return g_words[2 + CELL_PAD_BTN_OFFSET_DIGITAL1] | g_words[2 + CELL_PAD_BTN_OFFSET_DIGITAL2] << 8;
}
/* Reads until the buttons show, then counts the reads that keep them. */
static int press(unsigned mask, int* wait, int* held) {
    unsigned b = 0; *held = 0;
    for (*wait = 0; *wait < 200 && !((b = poll_buttons()) & mask); ++*wait) {}
    while (b & mask) { ++*held; b = poll_buttons(); }
    return *held > 0;
}
int main(void) {
    int wait, held;
    CHECK(sizeof(pad_vendor_hook_sink) / sizeof(pad_vendor_hook_sink[0]) == 3);
    g_connected[0] = 1;
    CHECK(put("0\n"));
    CHECK(cellPadInit(7) == CELL_OK);
    for (int i = 0; i < 200; i++) CHECK(poll_buttons() == 0);   /* one second */
    if (!getenv("PAD_FILE")) { CHECK(g_opens == 0); printf("PASS off\n"); return 0; }
    CHECK(g_opens >= 19 && g_opens <= 21);
    CHECK(put("0x4000 5"));
    CHECK(press(0x4000, &wait, &held)); CHECK(wait <= 10); CHECK(held == 5); CHECK(size_of() == 0);
    CHECK(put("0x0008 3"));                       /* the next command, right after the first */
    CHECK(press(0x0008, &wait, &held)); CHECK(wait <= 10); CHECK(held == 3); CHECK(size_of() == 0);
    CHECK(put("0x0040"));                         /* the default hold */
    CHECK(press(0x0040, &wait, &held)); CHECK(held == 40);
    printf("PASS on\n");
    return 0;
}
'''
MUTANTS = (
    (" && pad_now_ms() >= next_look", ""),
    ("#define PAD_FILE_INTERVAL_MS 50", "#define PAD_FILE_INTERVAL_MS 500"),
    ("next_look = pad_now_ms() + PAD_FILE_INTERVAL_MS;", "next_look = ~0ull;"),
    ("if (held_n > 0) { held_n--;", "if (held_n > 0 && pad_now_ms() >= next_look) { held_n--;"),
    ('fopen(pf_path, "wb"); if (w) fclose(w);', "0; (void)w;"),
)
SKIP = ("<windows.h>", "<xinput.h>", "win32_compat.h", "ppu_memory.h", "rsx_capture_event.h",
        "loadtime_trace.h", "#pragma comment(lib")


def build(compiler, folder, source, name):
    kept = [line for line in source.splitlines() if not any(token in line for token in SKIP)]
    folder.mkdir()
    (folder / "cellPad_under_test.c").write_text("\n".join(kept) + "\n", encoding="utf-8")
    head = base.HARNESS.split("int main(void)")[0]
    include = '#include "cellPad_under_test.c"'
    assert head.count(include) == 1
    head = "#include <stdlib.h>\n#include \"cellPad.h\"\n" + head.replace(include, COUNTER + include)
    (folder / "harness.c").write_text(head + MAIN, encoding="utf-8")
    exe = folder / (name + (".exe" if os.name == "nt" else ""))
    includes = [str(base.VENDOR / "libs/input"), str(base.VENDOR / "include"), str(folder)]
    if Path(compiler).name.lower().startswith("clang-cl"):
        command = [compiler, "/nologo", "/O2", "/W3", "/D_CRT_SECURE_NO_WARNINGS", *["/I" + p for p in includes],
                   str(folder / "harness.c"), "/Fe" + str(exe), "/Fo" + str(folder / "harness.obj")]
    else:
        command = [compiler, "-O2", "-Wall", "-Wextra", *["-I" + p for p in includes],
                   str(folder / "harness.c"), "-o", str(exe)]
    result = subprocess.run(command, capture_output=True, text=True, errors="replace")
    if result.returncode:
        raise SystemExit(f"{name}: build failed\n{result.stdout}{result.stderr}")
    return exe


def run(exe, folder, on):
    path = folder / "pad.txt"
    env = {k: v for k, v in os.environ.items() if not k.startswith("PAD_")}
    env["PAD_FILE_TEST"] = str(path)
    if on:
        env["PAD_FILE"] = str(path)
    return subprocess.run([str(exe)], capture_output=True, text=True, timeout=60, env=env)


def main():
    compiler = os.environ.get("MV_CLANG") or base.find_compiler()
    if not compiler:
        print("SKIP: no C compiler found", file=sys.stderr)
        return 0
    source = (base.VENDOR / "libs/input/cellPad.c").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="pad-file-") as td:
        td = Path(td)
        exe = build(compiler, td / "production", source, "production")
        for on in (False, True):
            result = run(exe, td / "production", on)
            if result.returncode:
                raise SystemExit(result.stdout + result.stderr)
        for number, (old, new) in enumerate(MUTANTS):
            assert source.count(old) == 1, old
            folder = td / f"mutant{number}"
            exe = build(compiler, folder, source.replace(old, new), f"mutant{number}")
            if run(exe, folder, True).returncode == 0:
                raise SystemExit(f"mutant {number} passes: {old}")
    print(f"PASS PAD_FILE: 20 looks a second, holds and acknowledgement unchanged; {len(MUTANTS)} mutants fail")
    return 0


if __name__ == "__main__":
    sys.exit(main())
