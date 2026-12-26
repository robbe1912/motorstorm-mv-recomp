cmake_minimum_required(VERSION 3.20)
project(ms1_recomp
    VERSION 0.1.0
    LANGUAGES C CXX
    DESCRIPTION "Recompiled PS3 game project (ps3recomp)"
)

# ---------------------------------------------------------------------------
# Standards
# ---------------------------------------------------------------------------
set(CMAKE_C_STANDARD 17)
set(CMAKE_C_STANDARD_REQUIRED ON)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# Preserve Debug symbols/assertions while optimizing the generated PPU and
# shared runtime. Put this before the runtime subdirectory so both inherit it.
option(PORT_OPTIMIZE_NATIVE "Optimize native code while retaining checks" OFF)
if(PORT_OPTIMIZE_NATIVE)
    if(MSVC)
        if(NOT CMAKE_C_COMPILER_ID MATCHES "Clang" OR
           NOT CMAKE_CXX_COMPILER_ID MATCHES "Clang")
            message(FATAL_ERROR "Checked native optimization on Windows requires clang-cl")
        endif()
        # /Od and /Ob0 force no-inline even with a later optimization argument.
        # Preserve cache defaults so configuring OFF restores ordinary Debug.
        foreach(lang IN ITEMS C CXX)
            string(REPLACE "/Od" "" CMAKE_${lang}_FLAGS_DEBUG "${CMAKE_${lang}_FLAGS_DEBUG}")
            string(REPLACE "/Ob0" "" CMAKE_${lang}_FLAGS_DEBUG "${CMAKE_${lang}_FLAGS_DEBUG}")
        endforeach()
        add_compile_options(/clang:-O1 /Ob1 /clang:-fno-strict-aliasing
                            /clang:-ffp-contract=off /UNDEBUG)
    else()
        add_compile_options(-O1 -fno-strict-aliasing -ffp-contract=off -UNDEBUG)
    endif()
endif()

# O2 with automatic inlining for the lifted guest units only. The guard and the flags are in
# src/guest_optimization.cmake.
option(PORT_OPTIMIZE_GUEST "Use O2 and automatic inlining for the lifted guest units; requires PORT_OPTIMIZE_NATIVE" OFF)

# O2 with automatic inlining for the authored native game sources (src/motorstorm)
# of the game target. The guard and the flags are in
# src/native_game_optimization.cmake.
option(PORT_OPTIMIZE_NATIVE_GAME "Use checked O2 and automatic inlining for the native game sources of src/motorstorm; requires PORT_OPTIMIZE_NATIVE" OFF)

# Measurement option: the release CRT (/MD) in the Debug build. The Debug CRT
# adds heap checks and checked iterators to the host code. Assertions stay on:
# nothing defines NDEBUG. Set the variable before the targets: each target reads
# it when CMake generates its compile command. The build identity records it.
option(PORT_RELEASE_CRT "Link the release CRT in the Debug build" OFF)
if(PORT_RELEASE_CRT)
    set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreadedDLL")
    set(port_release_crt true)
else()
    set(port_release_crt false)
endif()
file(WRITE "${CMAKE_BINARY_DIR}/crt.json" "{\"release\":${port_release_crt}}\n")

# ThinLTO and profile-guided optimization (#386), both off by default. The
# ordinary Debug build keeps every compile command and the link command.
# PORT_LTO: every unit of the game executable and of the runtime library it
# links compiles as ThinLTO bitcode. PORT_LTO_JOBS bounds the codegen jobs of
# the link step. PORT_PGO_MODE is off, generate or use; PORT_PGO_DIR is the
# profile directory of that mode. The guard and the flags are in
# src/lto_pgo.cmake. The build identity records both.
option(PORT_LTO "Compile every unit of the game executable and its runtime library as ThinLTO bitcode" OFF)
set(PORT_LTO_JOBS "8" CACHE STRING "Bound of the ThinLTO codegen jobs of the link step")
set(PORT_PGO_MODE "off" CACHE STRING "Profile-guided optimization: off, generate or use")
set(PORT_PGO_DIR "" CACHE PATH "Profile directory of PORT_PGO_MODE generate or use")

# PPU fast memory step 3. 1, the default: the read accessors of
# include/ps3emu/ppu_fastmem.h hold no label address, so Clang inlines them
# into the lifted code, and the gate gives the alias answer of a page of the
# alias window inline. 0: the path before that step. The definition reaches
# each unit of the build, also the lifted PPU units and the runtime
# subdirectory. The build identity records the value.
option(PORT_PPU_FM3 "PPU fast memory step 3: inline read accessors and alias answer of the gate" ON)
if(PORT_PPU_FM3)
    add_compile_definitions(PPU_FM3=1)
else()
    add_compile_definitions(PPU_FM3=0)
endif()

# x86 SIMD forms of the hot SPU helpers of the toolkit (rotqby, rotqbyi, cwd,
# cwx, fm, shufb, and the two local store accessors; SSE2 and SSSE3). 1, the
# default: the forms are active. 0: the scalar bodies before the change. The
# definition reaches each unit of the build. The build identity records the
# value. The SPU units build with SSSE3 enabled: the runtime units use
# -msse4.1, the lifted SPU units get it below.
option(PORT_SPU_SIMD "x86 SIMD forms of the hot SPU helpers" ON)
if(PORT_SPU_SIMD)
    add_compile_definitions(SPU_SIMD=1)
else()
    add_compile_definitions(SPU_SIMD=0)
endif()

# SPU_FLOAT_FAST selects the x86 fast forms of the SPU float helpers fa, fs,
# fm, fma, fms and fnms (one x86 operation inside a float scope). 1, the
# default: the fast forms are active. 0: the path before the change. The
# definition reaches each unit of the build. The build identity records the
# value. The fused family needs FMA3 in the host and makes a CPUID test.
option(PORT_SPU_FLOAT_FAST "x86 fast forms of the SPU float helpers" ON)
if(PORT_SPU_FLOAT_FAST)
    add_compile_definitions(SPU_FLOAT_FAST=1)
else()
    add_compile_definitions(SPU_FLOAT_FAST=0)
endif()

# SPU_FLOAT_TRUST_SCOPE selects the trust path of the SPU float fast forms
# in spu_float_simd.h and spu_helpers.h. The default adds no definition: the
# headers compile the code before the switch (each call probes MXCSR), and
# no compile command changes. With 1 this directory defines
# SPU_FLOAT_TRUST_SCOPE=1: the forms trust the mode of a float scope and
# skip the probe. The two headers hold always_inline functions, so one
# program must hold one definition: the directory defines the value before
# the first include, subdirectory and target, and no target defines its own.
# The build identity records the value. The switch needs SPU_FLOAT_FAST=1.
option(PORT_SPU_FLOAT_TRUST_SCOPE "SPU float fast forms trust the mode of a float scope" OFF)
if(PORT_SPU_FLOAT_TRUST_SCOPE)
    add_compile_definitions(SPU_FLOAT_TRUST_SCOPE=1)
endif()

# Prefer Ninja if available
if(NOT CMAKE_GENERATOR MATCHES "Ninja" AND NOT DEFINED ENV{CMAKE_GENERATOR})
    message(STATUS "Tip: use -G Ninja for faster builds")
endif()

# ---------------------------------------------------------------------------
# The two directories this project is built from
# ---------------------------------------------------------------------------
# PS3RECOMP_DIR is the toolkit checkout: include/, runtime/, libs/, tools/.
# RECOMP_DIR is where the lifter's output for THIS game lives. They are
# separate on purpose -- a port keeps its generated code in its own tree and
# points at whatever toolkit checkout it is building against:
#
#   cmake -B build -G Ninja \
#         -DPS3RECOMP_DIR=/path/to/ps3recomp \
#         -DRECOMP_DIR=/path/to/my_game/recompiled
#
if(NOT DEFINED PS3RECOMP_DIR)
    # Default: this project is still sitting inside ps3recomp/templates/project/
    set(PS3RECOMP_DIR "${CMAKE_CURRENT_SOURCE_DIR}/vendor/ps3recomp")
endif()
get_filename_component(PS3RECOMP_DIR "${PS3RECOMP_DIR}" ABSOLUTE)

set(PORT_PRIVATE_KEYS_DIR "${CMAKE_CURRENT_SOURCE_DIR}/game/private_keys" CACHE PATH
    "User-supplied private key headers; never committed")
foreach(key_header IN ITEMS ps3_edat_keys.h ps3_sdata_keys.h)
    if(NOT EXISTS "${PORT_PRIVATE_KEYS_DIR}/${key_header}")
        message(FATAL_ERROR "Supply your own ${key_header} in PORT_PRIVATE_KEYS_DIR. See docs/BUILDING.md.")
    endif()
endforeach()
include_directories("${PORT_PRIVATE_KEYS_DIR}")

set(RECOMP_DIR "${CMAKE_CURRENT_SOURCE_DIR}/build/generated/named/ppu" CACHE PATH
    "Directory holding the lifter's output: ppu_recomp.h and the lifted sources")
get_filename_component(RECOMP_DIR "${RECOMP_DIR}" ABSOLUTE)

message(STATUS "ps3recomp SDK:   ${PS3RECOMP_DIR}")
message(STATUS "Lifted output:   ${RECOMP_DIR}")

if(NOT EXISTS "${RECOMP_DIR}/ppu_recomp.h")
    message(FATAL_ERROR
        "No ppu_recomp.h in ${RECOMP_DIR}.\n"
        "That header and the lifted sources beside it are what "
        "tools/ppu_lifter.py writes. Run the lifter, drop its output there, "
        "or point -DRECOMP_DIR= at wherever it already is.")
endif()

# The lifted translation units. A game's lift is hundreds of generated files,
# so they are globbed rather than listed; re-run CMake after a fresh lift.
file(GLOB RECOMP_SOURCES CONFIGURE_DEPENDS
    "${RECOMP_DIR}/*.c"
    "${RECOMP_DIR}/*.cpp"
)
if(NOT RECOMP_SOURCES)
    message(FATAL_ERROR
        "${RECOMP_DIR} has a ppu_recomp.h but no .c or .cpp beside it. The "
        "lifted functions and the function table live in those; without them "
        "there is nothing to run.")
endif()
include("${CMAKE_CURRENT_SOURCE_DIR}/src/motorstorm/native_world.cmake")
list(LENGTH RECOMP_SOURCES RECOMP_SOURCE_COUNT)
message(STATUS "Lifted sources:  ${RECOMP_SOURCE_COUNT} file(s)")

# ---------------------------------------------------------------------------
# ps3recomp runtime library
# ---------------------------------------------------------------------------
# Built from source as a subdirectory rather than imported as a prebuilt
# archive. A static library carries none of its own link requirements, so an
# imported one arrives without SDL2, pthreads, the Metal frameworks or the
# Winsock/XInput imports -- the link then fails on every platform for a
# different reason. add_subdirectory hands all of that over with the target.
add_subdirectory("${PS3RECOMP_DIR}" "${CMAKE_BINARY_DIR}/ps3recomp_sdk"
                 EXCLUDE_FROM_ALL)
include("${CMAKE_CURRENT_SOURCE_DIR}/src/renderer_optimization.cmake")
motorstorm_configure_renderer_optimization("${PS3RECOMP_DIR}")
option(PORT_ENABLE_JOB_CAPTURE "Link the diagnostic native job capture owner" OFF)
if(PORT_ENABLE_JOB_CAPTURE AND NOT (PS3RECOMP_ATOMIC_OBSERVATION AND
   PS3RECOMP_EXECUTION_OBSERVATION AND PS3RECOMP_SPURS_SCHEDULER_OBSERVATION))
    message(FATAL_ERROR "PORT_ENABLE_JOB_CAPTURE requires all three ps3recomp observation options")
endif()
include("${CMAKE_CURRENT_SOURCE_DIR}/src/runtime_optimization.cmake")
motorstorm_configure_runtime_optimization()
# Measurement option (#155/#293): per-batch D3D12 draw records. Empty keeps the
# backend default (2048); the backend rejects anything but a power of two in
# 1024..8192 at compile time. Compare with the empty string, not truthiness:
# CMake reads 0, OFF, NO and FALSE as false, so `if(PORT_RSX_MAX_DRAWS)` would
# skip the checks for those and silently keep the default.
set(PORT_RSX_MAX_DRAWS "" CACHE STRING "Per-batch D3D12 draw records (empty = 2048)")
if(NOT PORT_RSX_MAX_DRAWS STREQUAL "")
    if(NOT PORT_RSX_MAX_DRAWS MATCHES "^[0-9]+$")
        message(FATAL_ERROR "PORT_RSX_MAX_DRAWS must be a number")
    endif()
    target_compile_definitions(ps3recomp_runtime PRIVATE RSX_MAX_DRAWS=${PORT_RSX_MAX_DRAWS})
    message(STATUS "D3D12 draw records per batch: ${PORT_RSX_MAX_DRAWS}")
endif()

# ---------------------------------------------------------------------------
# The HLE NID table
# ---------------------------------------------------------------------------
# Maps each firmware import NID onto the handler in the runtime that answers
# it. A port may keep a hand-curated one beside its lift; otherwise generate
# the canonical every-module table, which is what the toolkit's own boot
# harness uses.
if(EXISTS "${RECOMP_DIR}/ppu_hle_nids.cpp")
    set(HLE_NID_TABLE "${RECOMP_DIR}/ppu_hle_nids.cpp")
    message(STATUS "HLE NID table:   ${HLE_NID_TABLE}")
else()
    find_package(Python3 COMPONENTS Interpreter REQUIRED)
    set(HLE_NID_TABLE "${CMAKE_CURRENT_BINARY_DIR}/ppu_hle_nids.cpp")
    file(GLOB_RECURSE HLE_LIBRARY_SOURCES CONFIGURE_DEPENDS "${PS3RECOMP_DIR}/libs/*.c")
    add_custom_command(
        OUTPUT "${HLE_NID_TABLE}"
        COMMAND "${Python3_EXECUTABLE}"
                "${CMAKE_CURRENT_SOURCE_DIR}/scripts/gen_hle_nids.py"
                --out "${HLE_NID_TABLE}" --all
        DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/scripts/gen_hle_nids.py"
                "${PS3RECOMP_DIR}/include/ps3emu/nid.h"
                ${HLE_LIBRARY_SOURCES}
        COMMENT "Generating the HLE NID -> handler table")
    message(STATUS "HLE NID table:   generated (every module)")
endif()

# ---------------------------------------------------------------------------
# The game executable
# ---------------------------------------------------------------------------
# The PPU boot scaffold is compiled here rather than taken from the runtime
# library: every one of these files #includes the lifter's per-game
# ppu_recomp.h, so they can only be built against a particular lift.
set(PS3RECOMP_SCAFFOLD
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_loader.cpp"
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_hle.cpp"
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_fs.cpp"
    "${PS3RECOMP_DIR}/runtime/ppu/ppu_sysprx.cpp"
)

# ---------------------------------------------------------------------------
# Lifted SPU images (optional)
# ---------------------------------------------------------------------------
# A title that runs SPU work gets its images lifted into <SPU_DIR>/<image>/ by
# tools/spu_lifter.py, with a registration TU generated by
# tools/build_spu_workloads.py. cellSpurs dispatches them by content
# fingerprint, so the generated table is keyed to the images THIS build ships:
# a table generated from another release registers signatures that can never
# match, which is worse than shipping none. Both the table and the job-module
# registry self-register from constructors and are therefore optional -- a tree
# that has not lifted its SPU images yet configures and links without them.
set(SPU_DIR "${CMAKE_CURRENT_SOURCE_DIR}/build/generated/named/spu" CACHE PATH
    "Directory holding the lifted SPU images (<SPU_DIR>/<image>/spu_recomp.c)")
option(PORT_ENABLE_SPU "Compile and register the title's lifted SPU images" ON)
option(PORT_CAPTURE_ALLOW_UNLIFTED "Allow diagnostic capture without lifted SPU workloads" OFF)
include("${CMAKE_CURRENT_SOURCE_DIR}/scripts/job_capture_spu_guard.cmake")
job_capture_check_spu("${PORT_ENABLE_JOB_CAPTURE}" "${PORT_CAPTURE_ALLOW_UNLIFTED}"
                      "${PORT_ENABLE_SPU}" "${SPU_DIR}")

set(SPU_SOURCES "")
if(PORT_ENABLE_SPU)
    file(GLOB SPU_LIFTED CONFIGURE_DEPENDS "${SPU_DIR}/*/spu_recomp.c")
    if(SPU_LIFTED)
        list(LENGTH SPU_LIFTED SPU_IMAGE_COUNT)
        message(STATUS "Lifted SPU:      ${SPU_IMAGE_COUNT} image(s)")
        # The musttail indirect-branch fast path. Excluded from the runtime
        # library on purpose (see the SDK root CMakeLists): it must be built
        # here, by clang, or the tail call degrades to a plain call and a guest
        # loop that branches indirectly walks the thread stack off its guard
        # page a few thousand iterations in.
        list(APPEND SPU_SOURCES ${SPU_LIFTED}
             "${PS3RECOMP_DIR}/runtime/spu/spu_dispatch_mt.c")
        # Generated beside the lift; each is present only once its generator
        # has been run, so each is included only if it is actually here.
        foreach(gen IN ITEMS spu_workloads.c jobmods_register.c taskset_policy_bytes.c)
            if(EXISTS "${SPU_DIR}/${gen}")
                list(APPEND SPU_SOURCES "${SPU_DIR}/${gen}")
            else()
                message(STATUS "  (no ${gen} -- not registered)")
            endif()
        endforeach()
    else()
        message(STATUS "Lifted SPU:      none found in ${SPU_DIR}")
    endif()
endif()

# Bind only after both generated source lists exist. Each binding replaces
# its selected TU; the SPU compile properties below apply to that replacement.
motorstorm_bind_world_transforms()
# The GCM sync wait matcher of sys_timer.c (issue 333). The native game
# binding writes it from the verified original ELF. Attach the include path
# only to sys_timer.c so other units of ps3recomp_runtime keep their command.
set_source_files_properties(
    "${PS3RECOMP_DIR}/runtime/syscalls/sys_timer.c"
    TARGET_DIRECTORY ps3recomp_runtime
    PROPERTIES INCLUDE_DIRECTORIES "${CMAKE_BINARY_DIR}/native-world-input"
)
add_executable(${PROJECT_NAME}
    src/main.cpp
    src/stubs.cpp
    src/motorstorm/spu_pm_services.cpp
    ${PS3RECOMP_SCAFFOLD}
    ${HLE_NID_TABLE}
    ${RECOMP_SOURCES}
    ${SPU_SOURCES}
)

if(PORT_ENABLE_JOB_CAPTURE)
    target_sources(${PROJECT_NAME} PRIVATE
        src/motorstorm/job_capture.cpp
        src/motorstorm/job_capture_control.cpp
        src/motorstorm/job_capture_snapshot.cpp)
    target_compile_definitions(${PROJECT_NAME} PRIVATE PORT_ENABLE_JOB_CAPTURE=1)
endif()

motorstorm_configure_world_transforms(${PROJECT_NAME})

include("${CMAKE_CURRENT_SOURCE_DIR}/src/native_game_optimization.cmake")
motorstorm_configure_native_game_optimization("${PROJECT_NAME}")
include("${CMAKE_CURRENT_SOURCE_DIR}/src/lto_pgo.cmake")
motorstorm_configure_lto_pgo("${PROJECT_NAME}" ps3recomp_runtime "${PORT_LTO_JOBS}")

# The lifted SPU sources use bare #include "spu_context.h". Scope that include
# directory (and their flags) to those TUs alone: adding it to the whole target
# changes the compile command of every lifted PPU TU, and those are large enough
# that the needless rebuild is measured in tens of minutes.
#   SPU_USE_DISPATCH_MT -- route SPU_IB_DISPATCH through the musttail path.
#   -O2                 -- optional checked native O1 covers huge PPU TUs; the
#                          SPU sources are small and decode-hot, so they get
#                          full optimization. The last -O on the line wins.
#   -mssse3             -- SSSE3 is a host requirement (docs/BUILDING.md). The
#                          x86 forms of the hot SPU helpers (SPU_SIMD) need it:
#                          an SSSE3 form exists only in a unit built with SSSE3.
if(SPU_SOURCES)
    set_source_files_properties(${SPU_SOURCES} PROPERTIES
        INCLUDE_DIRECTORIES "${PS3RECOMP_DIR}/runtime/spu"
        COMPILE_DEFINITIONS SPU_USE_DISPATCH_MT)
    # Compile out local-store diagnostic probe gates on lifted SPU units only.
    # Keep SPU_LS_PROBES=1 on runtime/helper TUs and whenever any observer or
    # diagnostic job-capture option is active.
    if(NOT PORT_ENABLE_JOB_CAPTURE AND NOT PS3RECOMP_EXECUTION_OBSERVATION AND
       NOT PS3RECOMP_ATOMIC_OBSERVATION AND NOT PS3RECOMP_SPURS_SCHEDULER_OBSERVATION)
        set(SPU_LIFTED_ACTIVE "")
        foreach(spu_src IN LISTS SPU_SOURCES)
            get_filename_component(spu_src_name "${spu_src}" NAME)
            if(spu_src_name STREQUAL "spu_recomp.c")
                list(APPEND SPU_LIFTED_ACTIVE "${spu_src}")
            endif()
        endforeach()
        if(SPU_LIFTED_ACTIVE)
            set_property(SOURCE ${SPU_LIFTED_ACTIVE} APPEND PROPERTY
                COMPILE_DEFINITIONS SPU_LS_PROBES=0)
        endif()
    endif()
    if(MSVC AND CMAKE_CXX_COMPILER_ID MATCHES "Clang")
        # /clang arguments are forwarded after ordinary driver arguments.
        # Forward both levels so this per-source override wins.
        set_source_files_properties(${SPU_SOURCES} PROPERTIES COMPILE_OPTIONS "/clang:-O2;/clang:-mssse3")
    elseif(NOT MSVC)
        set_source_files_properties(${SPU_SOURCES} PROPERTIES COMPILE_OPTIONS "-O2;-mssse3")
    endif()
endif()

# app.rc carries the icon, the version block and the manifest, and needs a
# resource compiler. Listing it as a source on a host that has none is not a
# link error, it is a "no rule to make" for a file nothing can consume.
if(WIN32 AND EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/app.rc")
    target_sources(${PROJECT_NAME} PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/app.rc")
endif()

target_include_directories(${PROJECT_NAME} PRIVATE
    "${RECOMP_DIR}"                            # the generated ppu_recomp.h
    "${PS3RECOMP_DIR}/include"
    "${PS3RECOMP_DIR}/runtime/ppu"
    "${PS3RECOMP_DIR}/runtime/spu"
    "${PS3RECOMP_DIR}/runtime/memory"
    "${PS3RECOMP_DIR}/runtime/syscalls"
    "${PS3RECOMP_DIR}/runtime/platform"        # win32_compat.h and friends
    "${PS3RECOMP_DIR}/libs/video"
    "${CMAKE_CURRENT_SOURCE_DIR}/src"
)

target_link_libraries(${PROJECT_NAME} PRIVATE
    ps3recomp_runtime
)

# The runtime is C++, and on Apple also Objective-C. Letting CMake infer the
# link language from the generated C would leave the C++ standard library out.
set_target_properties(${PROJECT_NAME} PROPERTIES LINKER_LANGUAGE CXX)
# NOTE: cross-TU IPO for the lifted chunks was tried (2026-10-09) and reverted:
# thin-LTO hits "Load operand is not a pointer type" (LLVM 17.0.3 producer ==
# reader, bitcode incompatibility in lld), leaving function_table refs from
# chunk 009 unresolved. Revisit when the toolchain moves past LLVM 17.
# PORT_LTO selects ThinLTO for a measurement build (src/lto_pgo.cmake). The
# failed link above is a risk of that build on the same toolchain.

# Windows system import libraries. dbghelp symbolizes crash-handler addresses
# against the PDB, user32 and gdi32 are what the backend's window and its GDI
# present are made of, and winmm is timeBeginPeriod. None of the four names
# anything a POSIX linker can find; the D3D12 backend's own imports come in
# through the #pragma comment(lib) in libs/video/rsx_d3d12_backend.c.
if(WIN32)
    target_link_libraries(${PROJECT_NAME} PRIVATE
        dbghelp
        user32
        gdi32
        winmm
        # The D3D12 RSX backend's #pragma comment(lib) records its import libs
        # on the runtime objects, but its C-style &IID_* references also need
        # dxguid.lib for the GUID data symbols, which lld-link does not find in
        # dxgi.lib alone.
        d3d12
        dxgi
        d3dcompiler
        bcrypt
        dxguid
    )
endif()

# ---------------------------------------------------------------------------
# Compiler-specific flags
# ---------------------------------------------------------------------------
option(PORT_CPP_NONLOCAL_JUMPS "Support lifted C++ setjmp/longjmp across C-linkage dispatch helpers" OFF)
if(PORT_CPP_NONLOCAL_JUMPS AND (MSVC OR CMAKE_CXX_SIMULATE_ID STREQUAL "MSVC"))
    # /EHsc assumes extern-C calls cannot throw. A guest nonlocal return can
    # cross those dispatcher calls; retain synchronous unwinding, remove only
    # that assumption (do not convert access violations into C++ exceptions).
    target_compile_options(${PROJECT_NAME} PRIVATE
        "$<$<COMPILE_LANGUAGE:CXX>:/EHs>"
        "$<$<COMPILE_LANGUAGE:CXX>:/EHc->")
endif()
if(CMAKE_CXX_COMPILER_ID MATCHES "Clang|GNU")
    target_compile_options(${PROJECT_NAME} PRIVATE
        -Wall -Wextra -Wno-unused-parameter
        -fno-strict-aliasing
    )
elseif(MSVC)
    target_compile_options(${PROJECT_NAME} PRIVATE
        /W3 /wd4100 /wd4244 /wd4267
        /Zc:__cplusplus         # report correct __cplusplus value
        # ppu_recomp.h defines PPU_FENCE, the lowering of the guest's
        # sync/lwsync/eieio/isync, and in C that is <stdatomic.h>. The lifter
        # writes C++ by default, but --single-file writes ppu_recomp.c, and a
        # port that took it would not compile without this. The runtime's own
        # build already carries the same flag for the same reason.
        /experimental:c11atomics
    )
    target_compile_definitions(${PROJECT_NAME} PRIVATE
        _CRT_SECURE_NO_WARNINGS
    )
endif()

# The lifted translation units get their own flags; see src/guest_optimization.cmake.
include("${CMAKE_CURRENT_SOURCE_DIR}/src/guest_optimization.cmake")
motorstorm_guest_compile_options("${RECOMP_SOURCES}")

# ---------------------------------------------------------------------------
# Install
# ---------------------------------------------------------------------------
install(TARGETS ${PROJECT_NAME} RUNTIME DESTINATION bin)
