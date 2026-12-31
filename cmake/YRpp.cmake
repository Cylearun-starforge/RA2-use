# Reuse the local, ignored checkout offline, but never compile changed headers.
find_package(Git REQUIRED)
set(commit 8ed273522918b9eb81bd4d7af53211780a830984)
set(repo https://github.com/Phobos-developers/YRpp.git)
if(NOT EXISTS "${yrpp}/.git")
    execute_process(COMMAND "${GIT_EXECUTABLE}" init "${yrpp}" COMMAND_ERROR_IS_FATAL ANY)
endif()
set(git "${GIT_EXECUTABLE}" -C "${yrpp}")
execute_process(COMMAND ${git} status --porcelain --ignored
    OUTPUT_VARIABLE changes COMMAND_ERROR_IS_FATAL ANY)
if(changes)
    message(FATAL_ERROR "Unexpected changes in ${yrpp}. Save them and move the checkout aside.")
endif()
execute_process(COMMAND ${git} rev-parse --verify --quiet HEAD
    OUTPUT_VARIABLE head OUTPUT_STRIP_TRAILING_WHITESPACE)
if(NOT head STREQUAL commit)
    execute_process(COMMAND ${git} fetch --depth 1 "${repo}" "${commit}" COMMAND_ERROR_IS_FATAL ANY)
    execute_process(COMMAND ${git} checkout --detach "${commit}" COMMAND_ERROR_IS_FATAL ANY)
    execute_process(COMMAND ${git} rev-parse HEAD
        OUTPUT_VARIABLE head OUTPUT_STRIP_TRAILING_WHITESPACE COMMAND_ERROR_IS_FATAL ANY)
    if(NOT head STREQUAL commit)
        message(FATAL_ERROR "Expected YRpp ${commit}, got ${head}")
    endif()
endif()
