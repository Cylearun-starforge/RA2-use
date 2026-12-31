// RA2-use run directory: the Plan's file handshake with the launcher and the
// recorder. Plain Win32, no engine headers. The run directory is the Evidence
// directory of this QA run.
#include "ra2use_executor.h"
#include "ra2use_native.h"
#include "ra2use_win32.h"
#include <cstring>
#include <new>

struct RU_Run {
    RU_Context* context = nullptr;
    wchar_t root[512]{};
    bool started = false, reported = false;
    char label[28]{};
};

namespace {
const DWORD planLimit = 65536;

// One line with a CRLF ending, as the launcher and the recorder read it.
bool writeLine(const RU_Run& run, const wchar_t* name, const char* text) {
    wchar_t file[560];
    if (!ru::win::joinPath(run.root, name, file)) return false;
    HANDLE h = CreateFileW(file, GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    char line[96];
    const int length = std::snprintf(line, sizeof line, "%s\r\n", text);
    DWORD written = 0;
    const bool ok = length > 0 && length < int(sizeof line) && WriteFile(h, line, DWORD(length), &written, nullptr) &&
                    written == DWORD(length);
    CloseHandle(h);
    return ok;
}
RU_Context* readPlan(const RU_Run& run, int version) {
    wchar_t file[560];
    if (!ru::win::joinPath(run.root, L"plan.txt", file)) return nullptr;
    HANDLE h = CreateFileW(file, GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return nullptr;
    RU_Context* context = nullptr;
    const DWORD size = GetFileSize(h, nullptr);
    char* text = size && size <= planLimit ? new (std::nothrow) char[size + 1] : nullptr;
    DWORD read = 0;
    if (text && ReadFile(h, text, size, &read, nullptr) && read == size && !std::memchr(text, 0, size)) {
        text[size] = 0;
        context = RU_Create(text, version);
    }
    delete[] text;
    CloseHandle(h);
    return context;
}
}

RU_API RU_Run* __cdecl RU_RunOpen(const RU_Host* host, unsigned long long window, unsigned long pid,
                                  int version) noexcept {
    if (!ru::sized(host) || !host->trace) return nullptr;
    RU_Run* run = new (std::nothrow) RU_Run;
    if (!run) return nullptr;
    const DWORD n = GetEnvironmentVariableW(RU_BuildMarker(), run->root, 512);
    if (n && n < 512) run->context = readPlan(*run, version);
    char text[64];
    std::snprintf(text, sizeof text, "%llu %lu", window, pid);
    if (!run->context || !writeLine(*run, L"game.ready", text)) {
        RU_RunClose(run);
        return nullptr;
    }
    std::snprintf(text, sizeof text, "qa ready pid=%lu actions=%u", pid, unsigned(RU_ActionCount(run->context)));
    host->trace(host->user, text);
    return run;
}

RU_API void __cdecl RU_RunClose(RU_Run* run) noexcept {
    if (!run) return;
    RU_Destroy(run->context);
    delete run;
}

RU_API int __cdecl RU_RunStep(RU_Run* run, const RU_Snapshot* snapshot, const RU_Host* host,
                              RU_Result* result) noexcept {
    const int outBytes = ru::resultBytes(result);
    if (!run || !outBytes) return -1;
    RU_Signals signals{};
    signals.size = sizeof signals;
    signals.stop = ru::win::fileExists(run->root, L"stop.flag");
    signals.play = run->started || (!signals.stop && ru::win::fileExists(run->root, L"play.flag"));
    signals.ms = static_cast<long long>(GetTickCount64());
    RU_Result full{};
    full.size = sizeof full;
    if (RU_Step(run->context, snapshot, &signals, host, &full)) return -1;
    run->started = full.state != RU_STATE_WAITING;
    if (full.describe) std::memcpy(run->label, full.label, sizeof run->label);
    if (full.state == RU_STATE_FINISHED && !run->reported) {
        run->reported = true;
        writeLine(*run, L"result.txt", full.reason);
    }
    ru::writeResult(full, result, outBytes);
    return 0;
}

RU_API int __cdecl RU_RunDescribe(RU_Run* run, const RU_Snapshot* snapshot, const RU_Host* host) noexcept {
    if (!run || !RU_Describe(run->context, snapshot, host)) return 0;
    // The recorder answers with step-<label>.png.
    writeLine(*run, L"screenshot.request", run->label);
    return 1;
}
