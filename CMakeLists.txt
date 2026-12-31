cmake_minimum_required(VERSION 3.25)
if(NOT RA2USE_ARCH MATCHES "^(x86|x64)$")
    message(FATAL_ERROR "Select an MSVC target with cmake --preset x86 or cmake --preset x64")
endif()
include(cmake/MSVC.cmake)
project(RA2Use LANGUAGES CXX)
string(TOLOWER "${MSVC_CXX_ARCHITECTURE_ID}" arch)
if(NOT MSVC OR NOT arch STREQUAL RA2USE_ARCH)
    message(FATAL_ERROR "Expected MSVC ${RA2USE_ARCH}. Try reconfiguring with --fresh.")
endif()

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_MSVC_RUNTIME_LIBRARY MultiThreaded)
add_compile_options(/utf-8 /WX)
enable_testing()

set(out "${PROJECT_SOURCE_DIR}/out")
set(checks_dir "${out}/executor-${RA2USE_ARCH}")
add_library(ra2use_executor STATIC
    executor/ra2use_executor.cpp
    executor/ra2use_native.cpp
    executor/ra2use_run.cpp
    executor/ra2use_session.cpp
    executor/ra2use_state.cpp
)
set_target_properties(ra2use_executor PROPERTIES ARCHIVE_OUTPUT_DIRECTORY "${checks_dir}")
target_compile_options(ra2use_executor PRIVATE /W4 /permissive-)

# Check as soon as the linker finishes and again on demand via CTest.
function(check_trace target)
    set(trace_command "${CMAKE_COMMAND}" "-Dbinary=$<TARGET_FILE:${target}>"
        "-Dlinker=${CMAKE_LINKER}" -P "${PROJECT_SOURCE_DIR}/cmake/CheckTrace.cmake")
    add_custom_command(TARGET ${target} POST_BUILD COMMAND ${trace_command} VERBATIM)
    add_test(NAME ${target}_marker COMMAND ${trace_command})
endfunction()

foreach(check IN ITEMS executor_checks session_checks)
    add_executable(${check} tests/${check}.cpp)
    set_target_properties(${check} PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${checks_dir}")
    target_compile_options(${check} PRIVATE /W4 /permissive-)
    target_link_libraries(${check} PRIVATE ra2use_executor)
    add_test(NAME ${check} COMMAND ${check} "${checks_dir}/${check}-work")
    check_trace(${check})
endforeach()

if(RA2USE_ARCH STREQUAL "x64")
    add_executable(recorder recorder.cpp)
    set_target_properties(recorder PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${out}")
    target_compile_options(recorder PRIVATE /W4 /permissive-)
    target_link_libraries(recorder PRIVATE windowsapp d3d11 mfplat mfreadwrite
        mfuuid windowscodecs ole32 user32)
    add_test(NAME recorder_self_test COMMAND recorder --self-test "${out}/self-test")
else()
    set(yrpp "${out}/YRpp")
    add_custom_target(yrpp_headers
        COMMENT "Checking pinned YRpp headers"
        COMMAND "${CMAKE_COMMAND}" "-Dyrpp=${yrpp}" -P "${PROJECT_SOURCE_DIR}/cmake/YRpp.cmake"
        VERBATIM)

    add_library(RA2Use SHARED host/ra2use_host.cpp)
    add_dependencies(RA2Use yrpp_headers)
    set_target_properties(RA2Use PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${out}/host"
        ARCHIVE_OUTPUT_DIRECTORY "${out}/host")
    target_include_directories(RA2Use PRIVATE "${yrpp}")
    target_compile_definitions(RA2Use PRIVATE SYR_VER=2 NOMINMAX _CRT_SECURE_NO_WARNINGS)
    target_compile_options(RA2Use PRIVATE /Oy- /W3 /wd4731 /permissive)
    target_link_libraries(RA2Use PRIVATE ra2use_executor user32)
    check_trace(RA2Use)
endif()
