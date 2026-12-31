// Internal Win32 run-directory path helpers shared by ra2use_run.cpp and
// ra2use_session.cpp. Keep out of host-independent translation units.
#ifndef RA2USE_WIN32_H
#define RA2USE_WIN32_H

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <cstdio>

namespace ru::win {
inline bool joinPath(const wchar_t* root, const wchar_t* name, wchar_t (&out)[560]) noexcept {
    return swprintf_s(out, L"%s\\%s", root, name) > 0;
}
inline bool fileExists(const wchar_t* root, const wchar_t* name) noexcept {
    wchar_t file[560];
    return joinPath(root, name, file) && GetFileAttributesW(file) != INVALID_FILE_ATTRIBUTES;
}
}

#endif
