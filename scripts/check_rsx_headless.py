"""Check RSX_HEADLESS=1 offscreen D3D12 mode and scripts/run.py --headless wiring.

Verifies:
1. Source contract in vendor/ps3recomp/libs/video/rsx_d3d12_backend.c.
2. scripts/run.py --headless CLI validation, STARTUPINFO wShowWindow, inherited
   RSX_HEADLESS stripping, --rsx-switch conflict rejection, launch/final record
   fields, and headless monitor loop / --menu-replay start without a window.
3. On Windows: sliced rsx_headless_parse / rsx_headless_read_once /
   move_to_next_frame unit test, plus full-object compile and real D3D12
   offscreen lifecycle smoke test (WARP by default, --hardware optional)
   verifying hwnd==NULL, swap_chain==NULL, valid render_targets[0..1],
   frame_index flipping, pump_messages()==0, rsx_fps_stats_on_present calls,
   RSX_CAP_SCREEN_ONLY BMP readback across both buffers, and clean shutdown.
"""
import argparse
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "vendor/ps3recomp/libs/video/rsx_d3d12_backend.c"

sys.path.insert(0, str(ROOT / "scripts"))
import run as launcher
import runtime_profile as profile

CURATED = 'void authored(void) { if (getenv("SPU_PM_INTERP")) return; }\n'


def slice_between(text: str, start_marker: str, end_marker: str) -> str:
    start = text.index(start_marker)
    end = text.index(end_marker, start)
    return text[start:end]


def slice_headless_helpers(text: str) -> str:
    return slice_between(
        text,
        "/* RSX_HEADLESS: offscreen rendering without a Win32 window or DXGI swap chain.",
        "\n/* RSX_VSYNC: host Present sync policy.",
    )


def slice_move_to_next_frame(text: str) -> str:
    return (
        slice_between(
            text,
            "static void move_to_next_frame(int presented)",
            "\n}\n",
        )
        + "\n}\n"
    )


def check_source_contract(text: str) -> None:
    state = slice_between(text, "typedef struct {\n    /* Window */", "} D3D12State;")
    assert "int  headless;" in state, "D3D12State missing int headless field"

    init_body = slice_between(
        text,
        "int rsx_d3d12_backend_init(u32 width, u32 height, const char* title)",
        "\n}\n",
    )
    pos_read = init_body.index("rsx_headless_read_once(&s_d3d.headless)")
    pos_guard = init_body.index("if (!s_d3d.headless)")
    pos_win = init_body.index("create_window(width, height, title)")
    assert pos_read < pos_guard < pos_win, "create_window must be guarded by !s_d3d.headless after rsx_headless_read_once"
    pos_init = init_body.index("if (init_d3d12(width, height) != 0)")
    pos_unwind = init_body.index("release_d3d12_core_resources();", pos_init)
    assert pos_win < pos_init < pos_unwind, "failed init_d3d12 must unwind core resources"

    d3d_body = slice_between(text, "static int init_d3d12(u32 width, u32 height)", "\n}\n")
    assert "if (!s_d3d.headless)" in d3d_body, "init_d3d12 must guard swap chain creation with !s_d3d.headless"
    assert d3d_body.index("if (!s_d3d.headless)") < d3d_body.index("CreateSwapChainForHwnd("), (
        "CreateSwapChainForHwnd must be inside !s_d3d.headless"
    )
    assert d3d_body.index("if (!s_d3d.headless)") < d3d_body.index("MakeWindowAssociation("), (
        "MakeWindowAssociation must be inside !s_d3d.headless"
    )
    assert "D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET" in d3d_body, (
        "headless offscreen render target must set D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET"
    )
    assert "D3D12_RESOURCE_STATE_PRESENT" in d3d_body, (
        "headless offscreen render target must start in D3D12_RESOURCE_STATE_PRESENT"
    )
    assert "s_d3d.fence_values[s_d3d.frame_index] = 1;" in d3d_body, (
        "init_d3d12 must initialize fence_values[frame_index] = 1"
    )

    rf_body = slice_between(text, "static void render_frame(void)", "\n}\n")
    pos_pres_if = rf_body.index("if (s_present_this_frame)")
    pos_hl_guard = rf_body.index("if (!s_d3d.headless)", pos_pres_if)
    pos_params = rf_body.index("rsx_present_params(", pos_hl_guard)
    pos_present = rf_body.index("s_d3d.swap_chain->lpVtbl->Present(", pos_hl_guard)
    pos_batch = rf_body.index("rsx_record_batch_presented(&s_record_batch);", pos_present)
    pos_gscale = rf_body.index("gpu_scale_presented(s_d3d.frame_index);", pos_batch)
    pos_fps = rf_body.index("rsx_fps_stats_on_present();", pos_gscale)
    pos_vc = rf_body.index("vc_frame();", pos_fps)
    pos_move = rf_body.index("move_to_next_frame(s_present_this_frame);", pos_vc)
    assert pos_pres_if < pos_hl_guard < pos_params < pos_present < pos_batch < pos_gscale < pos_fps < pos_vc < pos_move, (
        "render_frame present order invalid"
    )

    pump_body = slice_between(text, "int rsx_d3d12_backend_pump_messages(void)", "\n}\n")
    pos_snap = pump_body.index("cpu_surface_snapshot_pending()")
    pos_flush = pump_body.index("cpu_surface_flush_recorded(1);")
    pos_svc = pump_body.index("cpu_surface_service(0);")
    pos_hwnd_guard = pump_body.index("if (s_d3d.hwnd)")
    pos_peek = pump_body.index("PeekMessageA(")
    assert pos_snap < pos_flush < pos_svc < pos_hwnd_guard < pos_peek, (
        "pump_messages must service cpu_surface unconditionally before hwnd-guarded PeekMessageA"
    )


class LauncherHeadlessTests(unittest.TestCase):
    def setUp(self):
        base = ROOT / "temp/self-tests/rsx-headless"
        base.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(prefix="authored-", dir=base)
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.exe = self.root / "build/native/ms1_recomp.exe"
        self.exe.parent.mkdir(parents=True)
        self.exe.write_bytes(b"authored inert executable identity; never executed")
        self.cfg = {k: self.root / k for k in ("elf", "ffmpeg", "userdata", "disc", "generated")}
        self.cfg["elf"].write_bytes(b"authored target identity; no original program")
        source = self.root / "vendor/ps3recomp"
        cap = source / profile.CAPABILITY_SOURCE
        cap.parent.mkdir(parents=True, exist_ok=True)
        cap.write_text(CURATED, encoding="utf-8")
        record = dict(
            path=str(self.exe),
            sha256=hashlib.sha256(self.exe.read_bytes()).hexdigest(),
            elf_sha256=hashlib.sha256(self.cfg["elf"].read_bytes()).hexdigest(),
            **profile.runtime_identity(source),
        )
        (self.exe.parent / "build_identity.json").write_text(json.dumps(record), encoding="utf-8")

    def launch(self, *options, extra_env=None, poll_seq=None, poll_fn=None, replay_fn=None):
        calls = []
        seq = list(poll_seq) if poll_seq is not None else [0]
        last_rc = seq[-1] if seq[-1] is not None else 0

        def poll():
            if poll_fn is not None:
                return poll_fn()
            return seq.pop(0) if seq else last_rc

        child = SimpleNamespace(
            pid=2147483647,
            returncode=last_rc,
            poll=poll,
            terminate=Mock(),
            wait=Mock(),
            kill=Mock(),
        )
        visible_mock = Mock(side_effect=AssertionError("visible_native_window must not be called in headless mode"))

        def fake_popen(*args, **kwargs):
            calls.append((args, kwargs))
            return child

        def fake_mem_status(ref):
            # Populate Memory struct fields (available_phys, available_commit) portably.
            ptr = ctypes.cast(ref, ctypes.POINTER(launcher.Memory))
            ptr.contents.available_phys = 16 * 1024**3
            ptr.contents.available_commit = 24 * 1024**3
            return 1

        fake_proc = SimpleNamespace(
            create_time=lambda: 123.5,
            memory_info=lambda: SimpleNamespace(private=64 * 1024**2),
            threads=lambda: [],
            cpu_percent=lambda *_: 1.0,
            num_threads=lambda: 2,
            io_counters=lambda: SimpleNamespace(read_bytes=0),
        )
        fake_windll = SimpleNamespace(
            kernel32=SimpleNamespace(GlobalMemoryStatusEx=fake_mem_status)
        )

        with ExitStack() as stack:
            for obj, name, value in [
                (launcher, "ROOT", self.root),
                (launcher, "config", lambda: self.cfg),
                (launcher, "visible_native_window", visible_mock),
                (launcher.psutil, "process_iter", lambda *_: []),
                (launcher.psutil, "disk_usage", lambda *_: SimpleNamespace(free=32 * 1024**3)),
                (launcher.psutil, "Process", lambda *_: fake_proc),
                (launcher.subprocess, "Popen", fake_popen),
                (launcher.subprocess, "STARTUPINFO", lambda: SimpleNamespace(dwFlags=0)),
                (launcher.subprocess, "STARTF_USESHOWWINDOW", 1),
                (launcher.subprocess, "CREATE_NO_WINDOW", 0),
                (launcher.ctypes, "windll", fake_windll),
                (launcher.time, "sleep", lambda *_: None),
            ]:
                stack.enter_context(patch.object(obj, name, value, create=True))
            stack.enter_context(patch("target_profile.gpu_memory_bytes", return_value=0))
            if replay_fn is not None:
                stack.enter_context(patch("menu_replay.replay", side_effect=replay_fn))
            stack.enter_context(patch("prune_runs.automatic"))
            stack.enter_context(patch("prune_latest_runs.automatic"))
            stack.enter_context(patch.object(sys, "argv", ["run.py", "--seconds", "1", *options]))
            patched_env = {"SPU_PM_INTERP": "1", "SPU_WP": "1"}
            if extra_env:
                patched_env.update(extra_env)
            stack.enter_context(patch.dict(os.environ, patched_env))
            out_buf = io.StringIO()
            with redirect_stdout(out_buf), redirect_stderr(io.StringIO()):
                launcher.main()
        self.assertEqual(len(calls), 1)
        runs = sorted((self.root / "temp/runs").glob("*/launch.json"))
        self.assertTrue(runs)
        launch = json.loads(runs[-1].read_text(encoding="utf-8"))
        final = json.loads(runs[-1].with_name("final.json").read_text(encoding="utf-8"))
        return launch, final, calls[0][1], visible_mock, out_buf.getvalue()

    def test_default_is_windowed_and_strips_inherited_rsx_headless(self):
        launch, final, kwargs, _, _ = self.launch(extra_env={"RSX_HEADLESS": "1"})
        self.assertNotIn("RSX_HEADLESS", kwargs["env"])
        self.assertEqual(kwargs["startupinfo"].wShowWindow, 5)
        self.assertIs(launch["headless"], False)
        self.assertIs(final["headless"], False)
        self.assertNotIn("RSX_HEADLESS", launch["environment"])
        self.assertNotIn("RSX_HEADLESS", final["environment"])

    def test_headless_flag_sets_env_startupinfo_record_and_window_ready(self):
        launch, final, kwargs, visible_mock, stdout = self.launch(
            "--headless", poll_seq=[None, 0]
        )
        self.assertEqual(kwargs["env"]["RSX_HEADLESS"], "1")
        self.assertEqual(kwargs["startupinfo"].wShowWindow, 0)
        self.assertIs(launch["headless"], True)
        self.assertIs(final["headless"], True)
        self.assertEqual(launch["environment"]["RSX_HEADLESS"], "1")
        self.assertEqual(final["environment"]["RSX_HEADLESS"], "1")
        self.assertIs(final["window_ready"], True)
        visible_mock.assert_not_called()
        self.assertIn("Headless mode active; no game window created", stdout)

    @staticmethod
    def _write_test_bmp(path: Path, width: int = 16, height: int = 16):
        row_stride = (width * 3 + 3) & ~3
        img_size = row_stride * height
        file_size = 54 + img_size
        header = struct.pack(
            "<2sIHHI", b"BM", file_size, 0, 0, 54
        ) + struct.pack(
            "<IIIHHIIIIII", 40, width, height, 1, 24, 0, img_size, 0, 0, 0, 0
        )
        rows = bytearray()
        for y in range(height):
            row = bytearray(row_stride)
            for x in range(width):
                bright = 245 if (x + y) % 2 == 0 else 40
                row[x * 3 : x * 3 + 3] = bytes((bright, bright, bright))
            rows.extend(row)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(header + bytes(rows))

    def test_headless_with_capture_menu_sets_both(self):
        launch, final, kwargs, visible_mock, _stdout = self.launch(
            "--headless", "--capture-menu", poll_seq=[None, 0]
        )
        self.assertIs(launch["headless"], True)
        self.assertEqual(kwargs["env"]["RSX_HEADLESS"], "1")
        self.assertEqual(kwargs["env"]["RSX_CAP_SCREEN_ONLY"], "1")
        self.assertIn("RSX_CAP", kwargs["env"])
        self.assertIs(final["window_ready"], True)
        visible_mock.assert_not_called()

    def test_headless_with_menu_replay_starts_replay_without_window(self):
        ref_path = self.root / "temp/target_ref.bmp"
        self._write_test_bmp(ref_path)
        elf_sha = hashlib.sha256(self.cfg["elf"].read_bytes()).hexdigest()
        profile_path = self.root / "temp/profile.json"
        profile_path.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "elf_sha256": elf_sha,
                    "steps": [
                        {
                            "label": "menu",
                            "reference": str(ref_path),
                            "roi": [0, 0, 16, 16],
                            "mode": "text",
                            "min_similarity": 0.5,
                            "mask": 0x4000,
                            "polls": 1,
                        }
                    ],
                    "target": {
                        "label": "race",
                        "reference": str(ref_path),
                        "roi": [0, 0, 16, 16],
                        "mode": "text",
                        "min_similarity": 0.5,
                    },
                }
            ),
            encoding="utf-8",
        )
        replay_calls = []
        replay_done = threading.Event()
        poll_count = [0]

        def fake_replay(run_dir, prof):
            replay_calls.append((run_dir, prof))
            replay_done.set()
            return {"status": "ok"}

        def wait_for_replay_poll():
            poll_count[0] += 1
            if poll_count[0] == 1:
                return None
            replay_done.wait(timeout=5.0)
            return 0

        launch, final, kwargs, visible_mock, _stdout = self.launch(
            "--headless",
            "--menu-replay",
            str(profile_path),
            poll_fn=wait_for_replay_poll,
            replay_fn=fake_replay,
        )
        self.assertIs(launch["headless"], True)
        self.assertEqual(kwargs["env"]["RSX_HEADLESS"], "1")
        self.assertEqual(kwargs["env"]["RSX_CAP_SCREEN_ONLY"], "1")
        self.assertIs(final["window_ready"], True)
        self.assertEqual(len(replay_calls), 1)
        self.assertEqual(Path(replay_calls[0][1]), profile_path)
        visible_mock.assert_not_called()

    def test_headless_rejects_non_shown_window_state(self):
        with self.assertRaises(SystemExit) as ctx:
            self.launch("--headless", "--window-state", "minimized")
        self.assertIn("--headless", str(ctx.exception))
        self.assertIn("minimized", str(ctx.exception))

    def test_rsx_switch_rsx_headless_rejected(self):
        for argv in (
            ("--rsx-switch", "RSX_HEADLESS=1"),
            ("--rsx-switch", "RSX_HEADLESS=0"),
            ("--headless", "--rsx-switch", "RSX_HEADLESS=1"),
        ):
            with self.subTest(argv=argv):
                with self.assertRaises(SystemExit) as ctx:
                    self.launch(*argv)
                self.assertIn("RSX_HEADLESS", str(ctx.exception))
                self.assertIn("launcher does not set", str(ctx.exception))


UNIT_HARNESS = r"""
#define _CRT_SECURE_NO_WARNINGS
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>

typedef uint32_t u32;
typedef uint64_t u64;
#define FRAME_COUNT 2

typedef struct FakeDevice FakeDevice;
typedef struct FakeDeviceVtbl {
    HRESULT (__stdcall *GetDeviceRemovedReason)(FakeDevice* self);
} FakeDeviceVtbl;
struct FakeDevice { FakeDeviceVtbl* lpVtbl; };

static HRESULT __stdcall fake_removed_reason(FakeDevice* d) { (void)d; return S_OK; }

typedef struct FakeQueue FakeQueue;
typedef struct FakeQueueVtbl {
    HRESULT (__stdcall *Signal)(FakeQueue* self, void* fence, u64 value);
} FakeQueueVtbl;
struct FakeQueue { FakeQueueVtbl* lpVtbl; u64 last_signal; int signal_calls; };

typedef struct FakeFence FakeFence;
typedef struct FakeFenceVtbl {
    u64 (__stdcall *GetCompletedValue)(FakeFence* self);
    HRESULT (__stdcall *SetEventOnCompletion)(FakeFence* self, u64 value, HANDLE ev);
} FakeFenceVtbl;
struct FakeFence { FakeFenceVtbl* lpVtbl; u64 completed; int wait_calls; };

typedef struct FakeSwap FakeSwap;
typedef struct FakeSwapVtbl {
    u32 (__stdcall *GetCurrentBackBufferIndex)(FakeSwap* self);
} FakeSwapVtbl;
struct FakeSwap { FakeSwapVtbl* lpVtbl; u32 idx; int calls; };

static HRESULT __stdcall fake_signal(FakeQueue* q, void* f, u64 v) {
    (void)f;
    q->last_signal = v;
    q->signal_calls++;
    return S_OK;
}
static u64 __stdcall fake_completed(FakeFence* f) { return f->completed; }
static HRESULT __stdcall fake_set_event(FakeFence* f, u64 v, HANDLE ev) {
    (void)v;
    f->wait_calls++;
    if (ev) SetEvent(ev);
    return S_OK;
}
static u32 __stdcall fake_backbuffer_idx(FakeSwap* s) { s->calls++; return s->idx; }

#define batch_ring_on() 0   /* RSX_BATCHES_IN_FLIGHT off: check_rsx_batch_ring.py has the ring */
static void batch_ring_next(int presented) { (void)presented; }
static int g_flip_signalled_calls = 0;
static u64 g_last_flip_signalled_val = 0;
static int g_gpu_scale_drained_calls = 0;
static u32 g_last_gpu_scale_drained_fi = 99;

static void rsx_flip_batch_signalled(void* fence, u64 value) {
    (void)fence;
    g_flip_signalled_calls++;
    g_last_flip_signalled_val = value;
}
static void gpu_scale_drained(u32 fi) {
    g_gpu_scale_drained_calls++;
    g_last_gpu_scale_drained_fi = fi;
}

static struct {
    FakeDevice* device;
    FakeQueue*  cmd_queue;
    FakeFence*  fence;
    HANDLE      fence_event;
    FakeSwap*   swap_chain;
    u64         fence_values[FRAME_COUNT];
    u32         frame_index;
    u32         buffers, back_buffer;
} s_d3d;

@HEADLESS_HELPERS@
@MOVE_TO_NEXT_FRAME@

#define CHECK(cond) do { \
    if (!(cond)) { \
        fprintf(stderr, "CHECK failed at line %d: %s\n", __LINE__, #cond); \
        return 1; \
    } \
} while (0)

static int run_unit_tests(void) {
    int v = -1;
    CHECK(rsx_headless_parse(NULL, &v) == 0 && v == 0);
    CHECK(rsx_headless_parse("", &v) == 0 && v == 0);
    CHECK(rsx_headless_parse("0", &v) == 0 && v == 0);
    CHECK(rsx_headless_parse("1", &v) == 0 && v == 1);

    const char* bad[] = { "2", "-1", "true", "false", "on", "off", "00", "01", " 1", "1 " };
    for (size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); i++) {
        v = 42;
        CHECK(rsx_headless_parse(bad[i], &v) == -1);
        CHECK(v == 42);
    }

    FakeDeviceVtbl dv = { fake_removed_reason };
    FakeQueueVtbl  qv = { fake_signal };
    FakeFenceVtbl  fv = { fake_completed, fake_set_event };
    FakeSwapVtbl   sv = { fake_backbuffer_idx };
    FakeDevice d = { &dv };
    FakeQueue  q = { &qv, 0, 0 };
    FakeFence  f = { &fv, 100, 0 };
    FakeSwap   s = { &sv, 1, 0 };

    memset(&s_d3d, 0, sizeof(s_d3d));
    s_d3d.device = &d;
    s_d3d.cmd_queue = &q;
    s_d3d.fence = &f;
    s_d3d.fence_event = CreateEventA(NULL, FALSE, FALSE, NULL);
    s_d3d.swap_chain = NULL;
    s_d3d.frame_index = 0;
    s_d3d.buffers = 2;
    s_d3d.back_buffer = 0;
    s_d3d.fence_values[0] = 1;
    s_d3d.fence_values[1] = 0;

    move_to_next_frame(1);
    CHECK(q.signal_calls == 1 && q.last_signal == 1);
    CHECK(g_flip_signalled_calls == 1 && g_last_flip_signalled_val == 1);
    CHECK(s_d3d.frame_index == 1 && s_d3d.back_buffer == 1);
    CHECK(g_gpu_scale_drained_calls == 1 && g_last_gpu_scale_drained_fi == 1);
    CHECK(s_d3d.fence_values[1] == 2);

    move_to_next_frame(0);
    CHECK(q.signal_calls == 2 && q.last_signal == 2);
    CHECK(s_d3d.frame_index == 1 && s_d3d.back_buffer == 1);
    CHECK(s_d3d.fence_values[1] == 3);

    move_to_next_frame(1);
    CHECK(q.signal_calls == 3 && q.last_signal == 3);
    CHECK(s_d3d.frame_index == 0 && s_d3d.back_buffer == 0);
    CHECK(s_d3d.fence_values[0] == 4);
    CHECK(s.calls == 0);

    s_d3d.swap_chain = &s;
    s.idx = 1;
    move_to_next_frame(0);
    CHECK(s.calls == 1);
    CHECK(s_d3d.back_buffer == 1);            /* the swap chain says which one is next */
    CHECK(s_d3d.frame_index == 0);            /* the allocators change with a present alone */
    s_d3d.buffers = 4;                        /* GCM_FLIP_LIMIT_RESERVE has more buffers than allocators */
    s.idx = 3;
    move_to_next_frame(1);
    CHECK(s_d3d.back_buffer == 3 && s_d3d.frame_index == 1);
    s_d3d.swap_chain = NULL;
    move_to_next_frame(1);
    CHECK(s_d3d.back_buffer == 0 && s_d3d.frame_index == 0);

    CloseHandle(s_d3d.fence_event);
    return 0;
}

static int run_env_mode(const char* mode) {
    int v = -99;
    int rc = rsx_headless_read_once(&v);
    if (strcmp(mode, "env-unset") == 0 || strcmp(mode, "env-empty") == 0 || strcmp(mode, "env-0") == 0) {
        CHECK(rc == 0 && v == 0);
        _putenv_s("RSX_HEADLESS", "1");
        int v2 = -99;
        CHECK(rsx_headless_read_once(&v2) == 0 && v2 == 0);
        return 0;
    }
    if (strcmp(mode, "env-1") == 0) {
        CHECK(rc == 0 && v == 1);
        _putenv_s("RSX_HEADLESS", "0");
        int v2 = -99;
        CHECK(rsx_headless_read_once(&v2) == 0 && v2 == 1);
        return 0;
    }
    if (strcmp(mode, "env-invalid") == 0) {
        CHECK(rc == -1 && v == -99);
        int v2 = -99;
        CHECK(rsx_headless_read_once(&v2) == -1 && v2 == -99);
        return 0;
    }
    fprintf(stderr, "unknown mode: %s\n", mode);
    return 2;
}

int main(int argc, char** argv) {
    if (argc < 2 || strcmp(argv[1], "unit") == 0)
        return run_unit_tests();
    return run_env_mode(argv[1]);
}
"""

SMOKE_HARNESS = r"""
#define COBJMACROS
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include <d3d12.h>
#include <dxgi1_4.h>

#include "rsx_d3d12_backend.h"
#include "rsx_commands.h"

/* Minimal runtime stubs for linking vendor/ps3recomp/libs/video/rsx_d3d12_backend.obj */
uint8_t* vm_base = NULL;
static rsx_backend* g_registered_backend = NULL;
static int g_fps_stats_presents = 0;

void rsx_set_backend(rsx_backend* b) { g_registered_backend = b; }
void rsx_fps_stats_on_present(void) { g_fps_stats_presents++; }

void (*g_rsx_before_progress)(int what);
int cellGcmOffsetIsDisplay(u32 offset) { (void)offset; return 0; }
u32 cellGcmResolveOffset(u32 offset) { return offset; }
u32 cellGcmResolveIO(u32 offset) { return offset; }
u32 cellGcmResolveLocated(u32 offset, u32 loc) { (void)loc; return offset; }
void* cellGcm_fifo_kick_event(void) { return NULL; }
int cellGcm_fifo_ready(void) { return 0; }
void cellGcm_put_kick_stats(int woke, unsigned long long now, unsigned long long frequency)
{ (void)woke; (void)now; (void)frequency; }
u64 cellGcm_flip_request_count(void) { return 0; }
void cellGcm_set_drain_boundary(void* fn, void* ctx) { (void)fn; (void)ctx; }
int cellGcm_with_fifo_boundary(int (*fn)(void*), void* ctx) { return fn ? fn(ctx) : 0; }

void rsx_capture_pad_configure(unsigned mask) { (void)mask; }
unsigned rsx_capture_pad_take(void) { return 0; }

int rsx_fetch_attrib(void* a, void* b, u32 c, float* d) { (void)a; (void)b; (void)c; (void)d; return 0; }
void rsx_fetch_vertex_prepared(void* a, void* b, void* c, void* d, void* e) { (void)a; (void)b; (void)c; (void)d; (void)e; }
void rsx_fetch_vertex_slots(void* a, void* b, void* c, void* d) { (void)a; (void)b; (void)c; (void)d; }
int rsx_find_vram_upload(u32 a, u32 b, u32* c, u32* d) { (void)a; (void)b; (void)c; (void)d; return 0; }
void rsx_reset_upload_claims(void) {}
float rsx_rd_bef(const u8* p) { (void)p; return 0.0f; }

float rsx_fp_alpha_ref(void* a) { (void)a; return 0.0f; }
int rsx_fp_apply_alpha_test_buffered(void* a, void* b, void* c, void* d) { (void)a; (void)b; (void)c; (void)d; return 0; }
int rsx_fp_apply_unnorm_scale(void* a, void* b, void* c, void* d) { (void)a; (void)b; (void)c; (void)d; return 0; }
int rsx_fp_canonical_program(void* a, void* b, void* c, void* d) { (void)a; (void)b; (void)c; (void)d; return 0; }
int rsx_fp_collect_constants(void* a, void* b, void* c, void* d) { (void)a; (void)b; (void)c; (void)d; return 0; }
int rsx_fp_decompile(void* a, void* b, void* c, void* d) { (void)a; (void)b; (void)c; (void)d; return -1; }
int rsx_fp_decompile_buffered_ex(void* a, void* b, void* c, void* d, void* e, void* f) { (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; return -1; }
int rsx_fp_decompile_buffered_native_depth(void* a, void* b, void* c, void* d, void* e, void* f, void* g) { (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; (void)g; return -1; }
u32 rsx_fp_program_size(const u32* a, u32 b) { (void)a; (void)b; return 0; }
u64 rsx_fp_structural_hash(const u32* a, u32 b) { (void)a; (void)b; return 0; }
u64 rsx_fp_structural_hash_sized(const u32* a, u32 b, u32* c) { (void)a; (void)b; (void)c; return 0; }
u32 rsx_fp_texture_units(const u32* a, u32 b) { (void)a; (void)b; return 0; }

int rsx_texture_argb_is_rgba(u32 f) { (void)f; return 0; }
u32 rsx_texture_component_remap(u32 a, u32 b) { (void)a; (void)b; return 0; }
int rsx_texture_decode(void* a, void* b, void* c, void* d, void* e, void* f, void* g, void* h) { (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; (void)g; (void)h; return -1; }
int rsx_texture_decode_volume(void* a, void* b, void* c, void* d, void* e, void* f, void* g, void* h, void* i) { (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; (void)g; (void)h; (void)i; return -1; }
int rsx_texture_layout(void* a, void* b, void* c, void* d, void* e, void* f) { (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; return 0; }
int rsx_texture_layout_pitched(void* a, void* b, void* c, void* d, void* e, void* f) { (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; return 0; }
int rsx_texture_mip_chain(void* a, void* b, void* c, void* d, void* e, void* f) { (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; return 0; }

void rsx_vertex_fetch_prepare(void* a, void* b) { (void)a; (void)b; }
int rsx_vp_analyze_inputs(void* a, void* b, void* c) { (void)a; (void)b; (void)c; return 0; }
int rsx_vp_decompile(void* a, void* b, void* c, void* d) { (void)a; (void)b; (void)c; (void)d; return -1; }
int rsx_vp_decompile_compact_ex(void* a, void* b, void* c, void* d, void* e, void* f) { (void)a; (void)b; (void)c; (void)d; (void)e; (void)f; return -1; }
u32 rsx_vp_program_extent_instrs(void* a, u32 b) { (void)a; (void)b; return 0; }
void rsx_vp_set_branch_base(u32 a) { (void)a; }

int vm_clean_since(u32 a, u32 b, u64 c) { (void)a; (void)b; (void)c; return 1; }
void vm_read_snapshot_set_handler(void* fn) { (void)fn; }
void vm_read_sync_mark_edge(u32 a, u32 b, u32 c) { (void)a; (void)b; (void)c; }
void vm_read_sync_mark_range(u32 a, u32 b) { (void)a; (void)b; }
void vm_read_sync_set_handler(void* fn) { (void)fn; }
void vm_read_sync_unmark_range(u32 a, u32 b) { (void)a; (void)b; }
volatile unsigned char vm_read_sync_pages[1u << 20];   /* no page has a mark */
void vm_memory_given_set_handler(void* fn) { (void)fn; }
void vm_write_sync_set_handler(void* fn) { (void)fn; }
u64 vm_watch(u32 a, u32 b) { (void)a; (void)b; return 0; }
int vm_watch_enable(void) { return 0; }
void vm_watch_stats(void* out) { (void)out; }

/* Exact prefix of D3D12State in vendor/ps3recomp/libs/video/rsx_d3d12_backend.c */
typedef struct {
    HWND hwnd;
    u32  width;
    u32  height;
    int  window_closed;
    int  headless;

    ID3D12Device*              device;
    ID3D12CommandQueue*        cmd_queue;
    IDXGISwapChain3*           swap_chain;
    ID3D12DescriptorHeap*      rtv_heap;
    u32                        rtv_descriptor_size;
    ID3D12Resource*            render_targets[5];
    u32                        buffers, back_buffer;
    ID3D12CommandAllocator*    cmd_allocators[2];
    ID3D12GraphicsCommandList* cmd_list;

    ID3D12Fence* fence;
    HANDLE       fence_event;
    u64          fence_values[2];
    u32          frame_index;
} D3D12StatePrefix;

static int g_found_backend_windows = 0;
static BOOL CALLBACK count_backend_windows(HWND hwnd, LPARAM lp) {
    (void)lp;
    char cls[64] = {0};
    if (GetClassNameA(hwnd, cls, (int)sizeof(cls)) > 0 &&
        strcmp(cls, "ps3recomp_d3d12") == 0) {
        g_found_backend_windows++;
    }
    return TRUE;
}

_Static_assert(D3D12_RESOURCE_STATE_PRESENT == 0 && D3D12_RESOURCE_STATE_COMMON == 0,
               "headless offscreen RT initial state relies on PRESENT == COMMON == 0");

#define CHECK(cond) do { \
    if (!(cond)) { \
        fprintf(stderr, "CHECK failed at line %d: %s\n", __LINE__, #cond); \
        return 1; \
    } \
} while (0)

int main(int argc, char** argv) {
    if (argc >= 2 && strcmp(argv[1], "invalid") == 0) {
        int rc = rsx_d3d12_backend_init(160, 90, "ms1-headless-invalid");
        CHECK(rc == -1);
        g_found_backend_windows = 0;
        EnumThreadWindows(GetCurrentThreadId(), count_backend_windows, 0);
        CHECK(g_found_backend_windows == 0);
        return 0;
    }

    int rc = rsx_d3d12_backend_init(160, 90, "ms1-headless-smoke");
    CHECK(rc == 0);
    CHECK(g_registered_backend != NULL);
    CHECK(g_registered_backend->userdata != NULL);

    D3D12StatePrefix* st = (D3D12StatePrefix*)g_registered_backend->userdata;
    CHECK(st->headless == 1);
    CHECK(st->hwnd == NULL);
    CHECK(st->swap_chain == NULL);
    CHECK(st->width == 160);
    CHECK(st->height == 90);
    CHECK(st->device != NULL);
    CHECK(st->cmd_queue != NULL);
    CHECK(st->rtv_heap != NULL);
    CHECK(st->render_targets[0] != NULL);
    CHECK(st->render_targets[1] != NULL);
    CHECK(st->render_targets[2] == NULL);
    CHECK(st->buffers == 2 && st->back_buffer == 0);
    CHECK(st->frame_index == 0);

    for (int i = 0; i < 2; i++) {
        D3D12_RESOURCE_DESC desc;
        st->render_targets[i]->lpVtbl->GetDesc(st->render_targets[i], &desc);
        CHECK(desc.Dimension == D3D12_RESOURCE_DIMENSION_TEXTURE2D);
        CHECK(desc.Width == 160);
        CHECK(desc.Height == 90);
        CHECK(desc.Format == DXGI_FORMAT_R8G8B8A8_UNORM);
        CHECK((desc.Flags & D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET) != 0);
    }

    g_found_backend_windows = 0;
    EnumThreadWindows(GetCurrentThreadId(), count_backend_windows, 0);
    CHECK(g_found_backend_windows == 0);

    /* Frame 0 warms up; frames 1..3 have distinct clear colors and one minimal draw
     * so RSX_CAP=1:3:1 + RSX_CAP_SCREEN_ONLY=1 captures both ping-pong offscreen RTs. */
    const u32 colors[4] = { 0xFF101010u, 0xFF2060A0u, 0xFFA04020u, 0xFF30B050u };
    const u32 expected_next_fi[4] = { 1u, 0u, 1u, 0u };
    for (int f = 0; f < 4; f++) {
        g_registered_backend->clear(g_registered_backend->userdata, 0xF0, colors[f], 1.0f, 0);
        g_registered_backend->draw_arrays(g_registered_backend->userdata, 5 /* TRIANGLES */, 0, 3);
        rsx_d3d12_backend_present();
        CHECK(st->frame_index == expected_next_fi[f] && st->back_buffer == expected_next_fi[f]);
        CHECK(rsx_d3d12_backend_pump_messages() == 0);
    }
    CHECK(g_fps_stats_presents == 4);

    ID3D12InfoQueue* iq = NULL;
    if (SUCCEEDED(st->device->lpVtbl->QueryInterface(
            st->device, &IID_ID3D12InfoQueue, (void**)&iq)) && iq) {
        UINT64 count = iq->lpVtbl->GetNumStoredMessages(iq);
        UINT64 errors = 0;
        for (UINT64 mi = 0; mi < count; mi++) {
            SIZE_T len = 0;
            iq->lpVtbl->GetMessage(iq, mi, NULL, &len);
            D3D12_MESSAGE* msg = (D3D12_MESSAGE*)malloc(len);
            if (msg && SUCCEEDED(iq->lpVtbl->GetMessage(iq, mi, msg, &len))) {
                if (msg->Severity <= D3D12_MESSAGE_SEVERITY_ERROR) {
                    fprintf(stderr, "[D3D12-IQ ERROR id=%d] %s\n", (int)msg->ID, msg->pDescription);
                    errors++;
                }
            }
            free(msg);
        }
        iq->lpVtbl->Release(iq);
        CHECK(errors == 0);
    }

    ID3D12Resource* rt0 = st->render_targets[0];
    ID3D12Resource* rt1 = st->render_targets[1];
    rt0->lpVtbl->AddRef(rt0);
    rt1->lpVtbl->AddRef(rt1);

    rsx_d3d12_backend_shutdown();
    CHECK(st->device == NULL);
    CHECK(st->cmd_queue == NULL);
    CHECK(st->rtv_heap == NULL);
    CHECK(st->render_targets[0] == NULL);
    CHECK(st->render_targets[1] == NULL);
    CHECK(st->cmd_allocators[0] == NULL);
    CHECK(st->cmd_allocators[1] == NULL);
    CHECK(st->cmd_list == NULL);
    CHECK(st->fence == NULL);
    CHECK(st->fence_event == NULL);
    CHECK(rt0->lpVtbl->Release(rt0) == 0);
    CHECK(rt1->lpVtbl->Release(rt1) == 0);

    g_found_backend_windows = 0;
    EnumThreadWindows(GetCurrentThreadId(), count_backend_windows, 0);
    CHECK(g_found_backend_windows == 0);

    /* Partial headless init failure (oversized offscreen target > 16384):
     * device, cmd_queue, and rtv_heap succeed, then CreateCommittedResource
     * fails. Unwind must release and clear every created core resource. */
    int fail_rc = rsx_d3d12_backend_init(65536, 65536, "ms1-headless-fail");
    CHECK(fail_rc == -1);
    CHECK(st->device == NULL);
    CHECK(st->cmd_queue == NULL);
    CHECK(st->rtv_heap == NULL);
    CHECK(st->render_targets[0] == NULL);
    CHECK(st->render_targets[1] == NULL);
    CHECK(st->cmd_allocators[0] == NULL);
    CHECK(st->cmd_list == NULL);
    CHECK(st->fence == NULL);
    CHECK(st->fence_event == NULL);
    return 0;
}
"""


def run_cmd(cmd: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)


def verify_bmp_pixel(path: Path, width: int, height: int, expected_rgb: tuple[int, int, int]) -> None:
    if not path.is_file():
        raise AssertionError(f"missing captured BMP: {path}")
    data = path.read_bytes()
    if len(data) < 54 or data[:2] != b"BM":
        raise AssertionError(f"invalid BMP header in {path} (size={len(data)})")
    pixel_offset = struct.unpack_from("<I", data, 10)[0]
    bmp_w, bmp_h = struct.unpack_from("<ii", data, 18)
    bpp = struct.unpack_from("<H", data, 28)[0]
    if bmp_w != width or abs(bmp_h) != height or bpp not in (24, 32):
        raise AssertionError(f"unexpected BMP format in {path}: {bmp_w}x{bmp_h} bpp={bpp}")
    bytes_pp = bpp // 8
    row_stride = (width * bytes_pp + 3) & ~3
    cx, cy = width // 2, height // 2
    row = (height - 1 - cy) if bmp_h > 0 else cy
    off = pixel_offset + row * row_stride + cx * bytes_pp
    b, g, r = data[off], data[off + 1], data[off + 2]
    if (r, g, b) != expected_rgb:
        raise AssertionError(f"{path}: center pixel RGB={(r, g, b)} != expected {expected_rgb}")


def run_windows_c_checks(text: str, use_warp: bool) -> str:
    import project

    build_env = project.build_environment()
    compiler = build_env["MV_CLANG"]

    with tempfile.TemporaryDirectory(prefix="ms-rsx-headless-") as tmp:
        tmp_dir = Path(tmp)

        # 1. Parser and move_to_next_frame unit test
        unit_c = tmp_dir / "unit_headless.c"
        unit_exe = tmp_dir / "unit_headless.exe"
        unit_src = (
            UNIT_HARNESS
            .replace("@HEADLESS_HELPERS@", slice_headless_helpers(text))
            .replace("@MOVE_TO_NEXT_FRAME@", slice_move_to_next_frame(text))
        )
        unit_c.write_text(unit_src, encoding="utf-8")
        res = run_cmd([
            compiler, "/nologo", "/TC", "/std:c17", "/O1", "/W3",
            str(unit_c), f"/Fo{tmp_dir}{os.sep}", f"/Fe{unit_exe}",
        ], env=build_env)
        if res.returncode != 0:
            sys.stderr.write(res.stdout + res.stderr)
            raise RuntimeError("unit_headless.c compile failed")

        res = run_cmd([str(unit_exe), "unit"], env=build_env)
        if res.returncode != 0:
            sys.stderr.write(res.stdout + res.stderr)
            raise RuntimeError("unit_headless parse/move_to_next_frame test failed")

        env_cases = [
            ("env-unset", None, None),
            ("env-empty", "", None),
            ("env-0", "0", None),
            ("env-1", "1", None),
            ("env-invalid", "2", "[D3D12] ERROR: invalid RSX_HEADLESS='2' (expected 0 or 1)"),
        ]
        for mode, val, err_expect in env_cases:
            ce = dict(build_env)
            if val is None:
                ce.pop("RSX_HEADLESS", None)
            else:
                ce["RSX_HEADLESS"] = val
            res = run_cmd([str(unit_exe), mode], env=ce)
            if res.returncode != 0:
                sys.stderr.write(res.stdout + res.stderr)
                raise RuntimeError(f"unit_headless {mode} failed")
            if err_expect and err_expect not in res.stderr:
                raise AssertionError(f"{mode}: expected {err_expect!r} in stderr, got {res.stderr!r}")

        # 2. Whole backend compile + real D3D12 headless lifecycle smoke test
        backend_obj = tmp_dir / "rsx_d3d12_backend.obj"
        smoke_c = tmp_dir / "smoke_headless.c"
        smoke_exe = tmp_dir / "smoke_headless.exe"
        smoke_c.write_text(SMOKE_HARNESS, encoding="utf-8")

        vroot = ROOT / "vendor" / "ps3recomp"
        includes = [vroot / "include", vroot / "runtime", vroot / "libs", vroot / "libs" / "video"]
        res = run_cmd([
            compiler, "/nologo", "/TC", "/std:c17", "/O1", "/D_CRT_SECURE_NO_WARNINGS",
            *[f"/I{p}" for p in includes],
            "/c", str(BACKEND), f"/Fo{backend_obj}",
        ], env=build_env)
        if res.returncode != 0:
            sys.stderr.write(res.stdout + res.stderr)
            raise RuntimeError("vendor rsx_d3d12_backend.c compile failed")

        res = run_cmd([
            compiler, "/nologo", "/TC", "/std:c17", "/O1", "/D_CRT_SECURE_NO_WARNINGS",
            *[f"/I{p}" for p in includes],
            str(smoke_c), str(backend_obj),
            f"/Fo{tmp_dir}{os.sep}", f"/Fe{smoke_exe}",
            "/link", "d3d12.lib", "dxgi.lib", "dxguid.lib", "d3dcompiler.lib",
            "user32.lib", "gdi32.lib", "bcrypt.lib",
        ], env=build_env)
        if res.returncode != 0:
            sys.stderr.write(res.stdout + res.stderr)
            raise RuntimeError("smoke_headless.exe link failed")

        base_env = dict(build_env)
        for k in list(base_env):
            if k.startswith(("RSX_", "CELLMARK_", "D3D12_")):
                base_env.pop(k, None)
        if use_warp:
            base_env["RSX_D3D12_WARP"] = "1"

        bad_env = dict(base_env)
        bad_env["RSX_HEADLESS"] = "bogus"
        res = run_cmd([str(smoke_exe), "invalid"], env=bad_env)
        if res.returncode != 0:
            sys.stderr.write(res.stdout + res.stderr)
            raise RuntimeError("smoke_headless invalid mode failed")
        if "[D3D12] ERROR: invalid RSX_HEADLESS='bogus' (expected 0 or 1)" not in res.stderr:
            raise AssertionError(f"missing invalid RSX_HEADLESS message in stderr: {res.stderr!r}")

        cap_dir = tmp_dir / "cap"
        run_env = dict(base_env)
        run_env["RSX_HEADLESS"] = "1"
        run_env["D3D12_DBG"] = "1"
        run_env["RSX_CAP"] = "1:3:1"
        run_env["RSX_CAP_DIR"] = str(cap_dir)
        run_env["RSX_CAP_SCREEN_ONLY"] = "1"
        res = run_cmd([str(smoke_exe)], env=run_env)
        if res.returncode != 0:
            sys.stderr.write(res.stdout + res.stderr)
            raise RuntimeError("smoke_headless headless lifecycle failed")
        if "[D3D12] Headless mode: 160x90 offscreen render targets (2 buffers, no swap chain)" not in res.stdout:
            raise AssertionError(f"missing headless init banner in stdout: {res.stdout!r}")

        expected_rgb = [
            (0x20, 0x60, 0xA0),
            (0xA0, 0x40, 0x20),
            (0x30, 0xB0, 0x50),
        ]
        for idx, rgb in enumerate(expected_rgb):
            verify_bmp_pixel(cap_dir / f"frame_{idx:02d}" / "backbuffer.bmp", 160, 90, rgb)

    return "WARP" if use_warp else "hardware"


def main() -> int:
    parser = argparse.ArgumentParser(description="Check RSX_HEADLESS=1 backend and scripts/run.py --headless.")
    parser.add_argument("--warp", action="store_true", help="Use the D3D12 WARP software adapter (default on Windows).")
    parser.add_argument("--hardware", action="store_true", help="Use default hardware adapter instead of WARP.")
    args = parser.parse_args()
    use_warp = args.warp or not args.hardware

    text = BACKEND.read_text(encoding="utf-8").replace("\r\n", "\n")
    check_source_contract(text)

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(LauncherHeadlessTests)
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    if not result.wasSuccessful():
        return 1

    if os.name != "nt":
        print("PASS: RSX_HEADLESS source contract and launcher tests (Windows D3D12 smoke skipped on non-Windows)")
        return 0

    adapter_label = run_windows_c_checks(text, use_warp=use_warp)
    print(
        f"PASS: RSX_HEADLESS source contract, {result.testsRun} launcher tests, parser/move_to_next_frame C unit tests, "
        f"and {adapter_label} D3D12 headless lifecycle (3 captured BMPs verified)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
