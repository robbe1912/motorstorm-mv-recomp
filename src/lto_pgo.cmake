# ThinLTO and profile-guided optimization of the game executable and of the
# runtime library it links (#386). Both are off by default, so the ordinary
# Debug build keeps every compile command and the link command.
#
# clang-cl compiles and lld-link links. lld-link is not the clang driver: it
# rejects /clang: arguments, so the link step receives what the driver adds
# for the same mode.
#
#   PORT_LTO      Every unit of both targets compiles as ThinLTO bitcode
#                 (/clang:-flto=thin). lld-link runs ThinLTO on bitcode input
#                 without a link option of its own. /opt:lldltojobs=<jobs>
#                 bounds its parallel codegen jobs, as --jobs bounds the
#                 compiler.
#   PORT_PGO_MODE off (the default), generate or use. generate and use
#                 exclude each other: one variable selects the mode.
#   PORT_PGO_DIR  generate: the directory of the raw profiles. The process
#                 writes <dir>/%p.profraw; scripts/run.py sets
#                 LLVM_PROFILE_FILE. Merge them into <dir>/default.profdata:
#                 llvm-profdata merge -o <dir>/default.profdata <dir>/*.profraw
#                 use: the directory that holds default.profdata.
#
# Call this once, after the last function adds sources to the game target.
# The build identity records what this function applied: lto-pgo.json.
function(motorstorm_configure_lto_pgo game_target runtime_target jobs)
    set(lto false)
    set(mode off)
    set(directory "")
    set(profile_sha256 "")
    if(PORT_LTO OR NOT PORT_PGO_MODE STREQUAL "off")
        if(NOT TARGET ${game_target} OR NOT TARGET ${runtime_target})
            message(FATAL_ERROR "ThinLTO and PGO require the game target and the runtime library target")
        endif()
        if(NOT MSVC OR NOT CMAKE_C_COMPILER_ID STREQUAL "Clang")
            message(FATAL_ERROR "ThinLTO and PGO are implemented for clang-cl only")
        endif()
        if(PORT_PGO_DIR)
            # One path form for the compile command and the record.
            cmake_path(CONVERT "${PORT_PGO_DIR}" TO_CMAKE_PATH_LIST directory)
            get_filename_component(directory "${directory}" ABSOLUTE)
        endif()
        set(compile_options "")
        set(link_options "")
        set(link_directories "")
        set(link_libraries "")
        if(PORT_LTO)
            if(NOT jobs MATCHES "^[1-9][0-9]*$")
                message(FATAL_ERROR "PORT_LTO_JOBS is a number above 0, not '${jobs}'")
            endif()
            set(compile_options /clang:-flto=thin)
            list(APPEND link_options "/opt:lldltojobs=${jobs}")
            set(lto true)
        endif()
        if(PORT_PGO_MODE STREQUAL "generate")
            if(NOT PORT_PGO_DIR)
                message(FATAL_ERROR "PORT_PGO_MODE generate requires PORT_PGO_DIR, the directory of the raw profiles")
            endif()
            # MOTORSTORM_PGO_GENERATE turns on the profile write of src/pgo_profile_flush.h.
            list(APPEND compile_options /clang:-fprofile-instr-generate /DMOTORSTORM_PGO_GENERATE=1)
            # The clang driver links this runtime from its resource directory.
            # The objects name the CRT of the build first (/MDd, /MD or /MT),
            # so the runtime uses that CRT.
            execute_process(COMMAND "${CMAKE_C_COMPILER}" /clang:-print-resource-dir
                OUTPUT_VARIABLE resource_dir RESULT_VARIABLE resource_result
                OUTPUT_STRIP_TRAILING_WHITESPACE ERROR_QUIET)
            get_filename_component(resource_dir "${resource_dir}" ABSOLUTE)
            set(profile_runtime "${resource_dir}/lib/windows/clang_rt.profile-x86_64.lib")
            if(NOT resource_result EQUAL 0 OR NOT EXISTS "${profile_runtime}")
                message(FATAL_ERROR "PORT_PGO_MODE generate requires the profile runtime of clang-cl: ${profile_runtime}")
            endif()
            set(link_directories "${resource_dir}/lib/windows")
            set(link_libraries clang_rt.profile-x86_64)
            set(mode generate)
        elseif(PORT_PGO_MODE STREQUAL "use")
            if(NOT PORT_PGO_DIR)
                message(FATAL_ERROR "PORT_PGO_MODE use requires PORT_PGO_DIR, the directory that holds default.profdata")
            endif()
            set(profile "${directory}/default.profdata")
            if(NOT EXISTS "${profile}")
                message(FATAL_ERROR "PORT_PGO_MODE use requires ${profile}. Merge the raw profiles of a generate run: llvm-profdata merge -o <dir>/default.profdata <dir>/*.profraw")
            endif()
            list(APPEND compile_options "/clang:-fprofile-instr-use=${profile}")
            file(SHA256 "${profile}" profile_sha256)
            set(mode use)
        elseif(NOT PORT_PGO_MODE STREQUAL "off")
            message(FATAL_ERROR "PORT_PGO_MODE is off, generate or use, not ${PORT_PGO_MODE}")
        endif()
        foreach(target IN ITEMS "${game_target}" "${runtime_target}")
            target_compile_options(${target} PRIVATE ${compile_options})
        endforeach()
        if(NOT link_options STREQUAL "")
            target_link_options(${game_target} PRIVATE ${link_options})
        endif()
        if(NOT link_directories STREQUAL "")
            target_link_directories(${game_target} PRIVATE "${link_directories}")
        endif()
        if(NOT link_libraries STREQUAL "")
            target_link_libraries(${game_target} PRIVATE ${link_libraries})
        endif()
    endif()

    set(directory_json null)
    set(profile_json null)
    if(NOT directory STREQUAL "")
        set(directory_json "\"${directory}\"")
    endif()
    if(NOT profile_sha256 STREQUAL "")
        set(profile_json "\"${profile_sha256}\"")
    endif()
    file(WRITE "${CMAKE_BINARY_DIR}/lto-pgo.json"
         "{\"lto\":${lto},\"pgo\":{\"mode\":\"${mode}\",\"directory\":${directory_json},\"profile_sha256\":${profile_json}}}\n")
endfunction()
