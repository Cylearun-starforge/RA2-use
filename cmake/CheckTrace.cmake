# Scan actual linked output, including embedded NUL bytes.
file(READ "${binary}" data HEX)
string(HEX "COMMANDLINK_QA_RUN" marker)
# Append a zero byte after each ASCII character (capture group 1 followed by 00).
string(REGEX REPLACE "(..)" "\\100" utf16le "${marker}")
string(FIND "${data}" "${utf16le}" offset)
if(offset EQUAL -1)
    message(FATAL_ERROR "${binary} lacks the UTF-16 COMMANDLINK_QA_RUN marker")
endif()

if(binary MATCHES "\\.dll$")
    execute_process(COMMAND "${linker}" /dump /headers /exports "${binary}"
        OUTPUT_VARIABLE pe COMMAND_ERROR_IS_FATAL ANY)
    if(NOT pe MATCHES "\\.syhks00[ \n]" OR NOT pe MATCHES " SyringeHandshake[ \n]")
        message(FATAL_ERROR "${binary} lacks the .syhks00 section or SyringeHandshake export")
    endif()
endif()
