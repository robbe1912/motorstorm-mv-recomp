"""MS_RENDER_SPLIT: the call sites of the parts of the render section.

Each edit is (old, new). Each new text is in its file once: that is the audit
of check_render_split.py. Each old text is the mutant of a missing hook.
"""
from pathlib import Path

ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / ".git").exists())
SHADOW = "src/motorstorm/shadow_pass.cpp"
BIND_AUTO = "src/motorstorm/bind_auto.cpp"
JOB_WAIT = "src/motorstorm/job_wait_adapter.cpp"
HLE = "vendor/ps3recomp/runtime/ppu/ppu_hle.cpp"
GCM = "vendor/ps3recomp/libs/video/cellGcmSys.c"
CMAKE = "src/motorstorm/native_world.cmake"

PART_INCLUDE = '#include "main_split.h"          /* MS_RENDER_SPLIT: the parts of the render section */\n'

# A C++ site is a scope; a C site is a token.
SHADOW_SCOPE = "void native_shadow_pass_scope(ppu_context* ctx) {\n    Runtime& rt = runtime();\n"
SHADOW_LIST = "void native_shadow_pass_list(ppu_context* ctx) {\n    Runtime& rt = runtime();\n"
BIND_AUTO_ENTRY = "void native_bind_auto(ppu_context* ctx) {\n    State& s = state();\n"
JOB_WAIT_ENTRY = "void motorstorm_job_marker_wait(ppu_context* ctx) {\n    State* runtime = nullptr;\n"
HLE_ENTRY = 'extern "C" void ps3_hle_call(uint32_t nid, ppu_context* ctx)\n{\n'
HLE_FASTMEM = '#include "ps3emu/ppu_fastmem.h" /* ppu_fm_arm (memory-diagnostic gate) */\n'
PUMP_ENTER = "    if (!GCM_PUMP_TRY_ENTER()) return;\n    long p = (long)GCM_PENDING_TAKE();\n"
PUMP_LEAVE = "    GCM_PUMP_LEAVE();\n}\n"
BOUNDARY_ENTER = "    if (!handler) return 0;\n    int result = 0;\n    AcquireSRWLockExclusive(&s_gcm_fifo_lock);\n"
BOUNDARY_LEAVE = "    ReleaseSRWLockExclusive(&s_gcm_fifo_lock);\n    return result;\n}\n"
CMAKE_GCM = ('    set_property(SOURCE "${PS3RECOMP_DIR}/libs/video/cellGcmSys.c" TARGET_DIRECTORY ps3recomp_runtime\n'
             '        APPEND PROPERTY COMPILE_DEFINITIONS "MOTORSTORM_MAIN_SPLIT=1")\n')


def part_scope(part):
    return f"    const MainSplitPart main_split_part({part});   /* MS_RENDER_SPLIT */\n"


HLE_INCLUDE = ('#ifdef MOTORSTORM_MAIN_SPLIT\n'
               '#include "motorstorm/main_split.h"   /* MS_RENDER_SPLIT: the parts of the render section */\n'
               '#endif\n')
HLE_MARK = ('#ifdef MOTORSTORM_MAIN_SPLIT\n' + part_scope("MS_PART_HLE") + '#endif\n')
PUMP_ENTER_NEW = ("    if (!GCM_PUMP_TRY_ENTER()) return;\n"
                  "#ifdef MOTORSTORM_MAIN_SPLIT\n"
                  "    const int split_part = main_split_part_enter(MS_PART_HOST);   /* MS_RENDER_SPLIT: the handlers the pump delivers */\n"
                  "#endif\n"
                  "    long p = (long)GCM_PENDING_TAKE();\n")
PUMP_LEAVE_NEW = ("#ifdef MOTORSTORM_MAIN_SPLIT\n"
                  "    main_split_part_leave(split_part);\n"
                  "#endif\n" + PUMP_LEAVE)
BOUNDARY_ENTER_NEW = ("    if (!handler) return 0;\n"
                      "#ifdef MOTORSTORM_MAIN_SPLIT\n"
                      "    const int split_part = main_split_part_enter(MS_PART_HOST);   /* MS_RENDER_SPLIT: the walker on the calling thread */\n"
                      "#endif\n"
                      "    int result = 0;\n    AcquireSRWLockExclusive(&s_gcm_fifo_lock);\n")
BOUNDARY_LEAVE_NEW = ("#ifdef MOTORSTORM_MAIN_SPLIT\n"
                      "    main_split_part_leave(split_part);\n"
                      "#endif\n" + BOUNDARY_LEAVE)
CMAKE_HLE = ('    # MS_RENDER_SPLIT: the HLE call mark of ppu_hle.cpp includes the same header.\n'
             '    set_source_files_properties("${PS3RECOMP_DIR}/runtime/ppu/ppu_hle.cpp" TARGET_DIRECTORY ps3recomp_runtime\n'
             '        PROPERTIES INCLUDE_DIRECTORIES "${MOTORSTORM_NATIVE_ROOT}/src")\n'
             '    set_property(SOURCE "${PS3RECOMP_DIR}/runtime/ppu/ppu_hle.cpp" TARGET_DIRECTORY ps3recomp_runtime\n'
             '        APPEND PROPERTY COMPILE_DEFINITIONS "MOTORSTORM_MAIN_SPLIT=1")\n')

SITE_EDITS = {
    SHADOW: [
        ('#include "native_draw_list.h"\n', PART_INCLUDE + '#include "native_draw_list.h"\n'),
        (SHADOW_SCOPE, SHADOW_SCOPE.replace("    Runtime& rt", part_scope("MS_PART_SHADOW") + "    Runtime& rt")),
        (SHADOW_LIST, SHADOW_LIST.replace("    Runtime& rt", part_scope("MS_PART_SHADOW") + "    Runtime& rt")),
    ],
    BIND_AUTO: [
        # Line 1, before the fixture ifdef: the production build includes the
        # part scope too (the call site is outside the ifdef).
        ('#ifdef MOTORSTORM_BIND_AUTO_FIXTURE\n', PART_INCLUDE + '#ifdef MOTORSTORM_BIND_AUTO_FIXTURE\n'),
        (BIND_AUTO_ENTRY, BIND_AUTO_ENTRY.replace("    State& s = state();", part_scope("MS_PART_BINDAUTO") + "    State& s = state();")),
    ],
    JOB_WAIT: [
        # After the block of Windows.h: the header includes windows.h itself.
        ('#include "ps3emu/spu_host_line_commit.h"   // SPURS_MARKER_WAKE=1: each commit of a guest line\n#endif\n',
         '#include "ps3emu/spu_host_line_commit.h"   // SPURS_MARKER_WAKE=1: each commit of a guest line\n#endif\n'
         + PART_INCLUDE),
        (JOB_WAIT_ENTRY, JOB_WAIT_ENTRY.replace("    State* runtime = nullptr;", part_scope("MS_PART_WAIT") + "    State* runtime = nullptr;")),
    ],
    HLE: [
        (HLE_FASTMEM, HLE_FASTMEM + HLE_INCLUDE),
        (HLE_ENTRY, HLE_ENTRY + HLE_MARK),
    ],
    GCM: [
        (PUMP_ENTER, PUMP_ENTER_NEW),
        (PUMP_LEAVE, PUMP_LEAVE_NEW),
        (BOUNDARY_ENTER, BOUNDARY_ENTER_NEW),
        (BOUNDARY_LEAVE, BOUNDARY_LEAVE_NEW),
    ],
    CMAKE: [
        (CMAKE_GCM, CMAKE_GCM + CMAKE_HLE),
    ],
}

FILES = list(SITE_EDITS)


def read(path):
    """The text of a file with LF line ends."""
    return (ROOT / path).read_bytes().decode("utf-8").replace("\r\n", "\n")
