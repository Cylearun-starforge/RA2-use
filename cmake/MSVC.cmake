# Ninja has no -A support. Select the requested VS toolchain before project().
find_program(VSWHERE vswhere
    HINTS "$ENV{ProgramFiles\(x86\)}/Microsoft Visual Studio/Installer" REQUIRED)
execute_process(
    COMMAND "${VSWHERE}" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64
            -property installationPath -utf8
    OUTPUT_VARIABLE vs OUTPUT_STRIP_TRAILING_WHITESPACE ENCODING UTF-8
    COMMAND_ERROR_IS_FATAL ANY)
if(NOT vs)
    message(FATAL_ERROR "Install Visual Studio with the MSVC x86/x64 tools and Windows SDK.")
endif()

execute_process(
    COMMAND cmd /d /c call "${vs}/Common7/Tools/VsDevCmd.bat"
            -arch=${RA2USE_ARCH} -host_arch=x64 -no_logo >nul && set PATH && set INCLUDE && set LIB
    OUTPUT_VARIABLE devenv COMMAND_ERROR_IS_FATAL ANY)
foreach(name IN ITEMS "[Pp][Aa][Tt][Hh]" INCLUDE LIB)
    string(REGEX MATCH "(^|\n)(${name})=([^\n]*)" entry "${devenv}")
    if(NOT entry)
        message(FATAL_ERROR "VsDevCmd did not set ${name}")
    endif()
    set(ENV{${CMAKE_MATCH_2}} "${CMAKE_MATCH_3}")
endforeach()
set(CMAKE_CXX_COMPILER cl.exe)

# Ninja will build in a fresh shell. Bake SDK and toolset paths into its rules.
file(TO_CMAKE_PATH "$ENV{INCLUDE}" CMAKE_CXX_STANDARD_INCLUDE_DIRECTORIES)
file(TO_CMAKE_PATH "$ENV{LIB}" libdirs)
link_directories(${libdirs})
