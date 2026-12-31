// RA2-use Session: the game-side end of the local channel. Plain Win32, no
// engine headers. It owns the pipe and the Session's files and feeds the Action
// executor; it runs no Action itself and has no list of Action kinds.
#include "ra2use_session.h"
#include "ra2use_native.h"
#include "ra2use_win32.h"
#include <cstring>
#include <new>
#include <string>
#include <vector>

struct RU_Session {
    RU_Context* context = nullptr;
    wchar_t root[512]{};
    HANDLE pipe = INVALID_HANDLE_VALUE;
    unsigned long pid = 0;
    bool connected = false, started = false, reported = false, summarized = false;
    std::string in, out; // bytes not yet parsed, bytes not yet written

    // The one request in flight. One request, one reply.
    enum Kind { None, Action, Wait } kind = None;
    int id = 0, waitFrame = 0;
    RU_Action action{};
    bool ran = false; // the Action ran; the reply waits for its `dump` lines
    int ranFrame = 0, ranElapsed = 0, ranIndex = 0;
    char failure[32]{};
    std::vector<std::string> trace; // Trace lines of the Action in flight
    int traceDropped = 0;           // lines beyond what one reply carries

    char label[28]{};
    int state = RU_STATE_WAITING, startFrame = -1, endFrame = -1;
    char reason[32]{};
    int requests = 0, actions = 0, failed = 0, refused = 0, withdrawn = 0, connections = 0;
    int panelDisabled = 0, sawPanelDisabled = 0;
};

namespace {
const size_t lineLimit = 256;   // a request line
const size_t outLimit = 1 << 20; // replies a client has not read yet

// ---- Files of the run directory ----
bool exists(const RU_Session& s, const wchar_t* name) { return ru::win::fileExists(s.root, name); }
bool writeFile(const RU_Session& s, const wchar_t* name, const std::string& text, bool append) {
    wchar_t file[560];
    if (!ru::win::joinPath(s.root, name, file)) return false;
    HANDLE h = CreateFileW(file, append ? FILE_APPEND_DATA : GENERIC_WRITE, FILE_SHARE_READ, nullptr,
                           append ? OPEN_ALWAYS : CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    DWORD written = 0;
    const bool ok = WriteFile(h, text.data(), DWORD(text.size()), &written, nullptr) && written == text.size();
    CloseHandle(h);
    return ok;
}

// ---- JSON text ----
void quote(std::string& out, const char* text) {
    out += '"';
    for (const char* p = text ? text : ""; *p; ++p) {
        const unsigned char ch = static_cast<unsigned char>(*p);
        if (ch == '"' || ch == '\\') {
            out += '\\';
            out += *p;
        } else if (ch < 0x20) {
            char code[8];
            std::snprintf(code, sizeof code, "\\u%04x", ch);
            out += code;
        } else {
            out += *p; // UTF-8 passes through
        }
    }
    out += '"';
}
void field(std::string& out, const char* name, int value) {
    char text[64];
    std::snprintf(text, sizeof text, ",\"%s\":%d", name, value);
    out += text;
}
void field(std::string& out, const char* name, const char* value) {
    out += ",\"";
    out += name;
    out += "\":";
    quote(out, value);
}

const char* stateName(int state) {
    return state == RU_STATE_FINISHED ? "finished" : state == RU_STATE_PLAYING ? "playing" : "waiting";
}

// The part every reply has. `frame` is the logic frame the request was answered
// on; for an Action that ran, the frame it ran on.
std::string head(const RU_Session& s, int id, const char* request, const char* status, const char* why, int frame,
                 const RU_Snapshot& snap) {
    char text[96];
    std::snprintf(text, sizeof text, "{\"id\":%d,\"protocol\":%d", id, RU_SESSION_PROTOCOL);
    std::string out = text;
    field(out, "request", request);
    field(out, "status", status);
    field(out, "reason", why);
    field(out, "frame", frame);
    field(out, "session", stateName(s.state));
    field(out, "result", s.reason);
    field(out, "singlePlayer", snap.singlePlayer ? 1 : 0);
    field(out, "inputAllowed", snap.inputAllowed ? 1 : 0);
    field(out, "panelDisabled", s.panelDisabled);
    return out;
}
void send(RU_Session& s, std::string& reply) {
    reply += "}\n";
    if (s.connected && s.out.size() + reply.size() <= outLimit) s.out += reply;
}
void actionFields(std::string& out, const RU_Action& a) {
    field(out, "verb", a.verb);
    field(out, "arg", a.arg);
    field(out, "x", a.x);
    field(out, "y", a.y);
}

void traceLine(const RU_Host& host, const char* format, const char* a, const char* b = "", const char* c = "") {
    char text[160];
    std::snprintf(text, sizeof text, format, a, b, c);
    host.trace(host.user, text);
}

void refuse(RU_Session& s, const RU_Host& host, const RU_Snapshot& snap, int id, const char* request,
            const char* why, const RU_Action* action = nullptr) {
    ++s.refused;
    traceLine(host, "qa session refused request=%s reason=%s", request, why);
    std::string reply = head(s, id, request, "refused", why, snap.frame, snap);
    if (action) {
        actionFields(reply, *action);
        field(reply, "ran", 0);
    }
    send(s, reply);
}

// The Action in flight ran: write its record, then answer.
void complete(RU_Session& s, const RU_Snapshot& snap) {
    const bool ok = !s.failure[0];
    ++s.actions;
    s.failed += !ok;
    char numbers[96];
    std::snprintf(numbers, sizeof numbers, "{\"index\":%d,\"at\":%d,\"frame\":%d", s.ranIndex, s.ranElapsed,
                  s.ranFrame);
    std::string record = numbers;
    actionFields(record, s.action);
    field(record, "status", ok ? "ok" : "failed");
    field(record, "reason", s.failure);
    record += "}\n";
    writeFile(s, L"session.jsonl", record, true);

    std::string reply = head(s, s.id, "action", ok ? "ok" : "failed", s.failure, s.ranFrame, snap);
    actionFields(reply, s.action);
    field(reply, "ran", 1);
    field(reply, "at", s.ranElapsed);
    field(reply, "index", s.ranIndex);
    reply += ",\"trace\":[";
    for (size_t i = 0; i < s.trace.size(); ++i) {
        if (i) reply += ',';
        quote(reply, s.trace[i].c_str());
    }
    reply += ']';
    if (s.traceDropped) field(reply, "traceDropped", s.traceDropped); // they are in the log all the same
    send(s, reply);
    s.kind = RU_Session::None;
    s.ran = false;
    s.trace.clear();
    s.traceDropped = 0;
}

// The agent is gone, or its request cannot be answered any more. An Action that
// has not run yet is taken back, so that it cannot run unobserved later.
void withdraw(RU_Session& s, const RU_Host& host) {
    if (s.kind == RU_Session::Action && !s.ran && RU_Withdraw(s.context)) {
        ++s.withdrawn;
        traceLine(host, "qa session withdrawn verb=%s arg=%s", s.action.verb, s.action.arg);
    }
}
void drop(RU_Session& s, const RU_Host& host, const RU_Snapshot& snap) {
    withdraw(s, host);
    if (s.kind == RU_Session::Action && s.ran) complete(s, snap); // keeps the record; nobody reads the reply
    s.kind = RU_Session::None;
    s.trace.clear();
    s.in.clear();
    s.out.clear();
    s.connected = false;
    DisconnectNamedPipe(s.pipe);
    ConnectNamedPipe(s.pipe, nullptr); // listen for the next agent; does not block
}

bool space(char c) { return c == ' ' || c == '\t' || c == '\r'; }
bool integer(const std::string& text, int& out) {
    if (text.empty() || text.size() > 11) return false;
    size_t i = text[0] == '-' ? 1 : 0;
    if (i == text.size()) return false;
    long long value = 0;
    for (; i < text.size(); ++i) {
        if (text[i] < '0' || text[i] > '9') return false;
        value = value * 10 + (text[i] - '0');
    }
    if (text[0] == '-') value = -value;
    if (value < -2147483647LL - 1 || value > 2147483647LL) return false;
    out = int(value);
    return true;
}

void describeState(RU_Session& s, int id, const RU_Snapshot& snap) {
    std::string reply = head(s, id, "state", "ok", "", snap.frame, snap);
    field(reply, "actions", s.actions);
    // Outside a single-player game only the gates above are reported.
    // The one state query is the executor's RU_State; nothing is derived here.
    const int length = snap.singlePlayer ? RU_State(&snap, nullptr, 0) : -1;
    if (length >= 0) {
        std::string state(size_t(length) + 1, '\0');
        RU_State(&snap, &state[0], length + 1);
        state.resize(size_t(length));
        reply += ",\"state\":";
        reply += state;
        // What the host's panel shows; RU_State does not carry it.
        char panel[160];
        std::snprintf(panel, sizeof panel,
                      ",\"panel\":{\"viewWidth\":%d,\"viewHeight\":%d,\"aiming\":%d,\"draws\":%d,\"targetId\":%d,"
                      "\"targetX\":%d,\"targetY\":%d,\"texts\":[",
                      snap.viewWidth, snap.viewHeight, snap.aiming, snap.draws, snap.targetId, snap.targetX,
                      snap.targetY);
        reply += panel;
        bool first = true;
        for (int i = 0; snap.texts && i < snap.textCount; ++i) {
            const RU_Text& t = snap.texts[i];
            if (!t.utf8 || !t.utf8[0]) continue;
            char at[48];
            std::snprintf(at, sizeof at, "%s{\"x\":%d,\"y\":%d", first ? "" : ",", t.x, t.y);
            reply += at;
            field(reply, "text", t.utf8);
            reply += '}';
            first = false;
        }
        reply += "]}";
    }
    send(s, reply);
}

void describeGrid(RU_Session& s, int id, const RU_Snapshot& snap, const RU_Host& host,
                  const std::vector<std::string>& part, bool stopping) {
    int x, y, radius;
    const bool typed = part.size() == 6;
    if ((part.size() != 5 && !typed) || !integer(part[2], x) || !integer(part[3], y) ||
        !ru::isValidCell(x, y) || !integer(part[4], radius) || radius < 1 || radius > RU_MAX_GRID_RADIUS ||
        (typed && (part[5].size() > RU_MAX_ARG || part[5].find('\0') != std::string::npos ||
                   !ru::isValidTypeName(part[5].c_str()))))
        return refuse(s, host, snap, id, "grid", "malformed");
    if (!snap.singlePlayer) return refuse(s, host, snap, id, "grid", "not-single-player");
    if (stopping) return refuse(s, host, snap, id, "grid", "game-exiting");
    if (host.size < RU_SIZE_THROUGH(RU_Host, grid) || !host.grid)
        return refuse(s, host, snap, id, "grid", "unsupported");
    const auto* build = typed ? ru::offered(snap, part[5].c_str()) : nullptr;
    if (typed && (!build || build->state != RU_BUILD_READY))
        return refuse(s, host, snap, id, "grid", "not-ready");

    const int width = radius * 2 + 1;
    std::vector<RU_GridCell> cells(width * width);
    const char* type = build ? build->type : nullptr;
    const int status = host.grid(host.user, x, y, radius, type, cells.data());
    if (status != RU_ORDER_ACCEPTED)
        return refuse(s, host, snap, id, "grid", status == RU_ORDER_NOT_READY ? "not-ready" : "refused");
    std::string reply = head(s, id, "grid", "ok", "", snap.frame, snap);
    reply += ",\"grid\":{\"x\":" + std::to_string(x);
    field(reply, "y", y);
    field(reply, "radius", radius);
    if (type) field(reply, "type", type);
    reply += ",\"cells\":[";
    for (int i = 0; i < width * width; ++i) {
        const auto& cell = cells[i];
        const int cx = x - radius + i % width, cy = y - radius + i / width;
        if (i) reply += ',';
        reply += "{\"x\":" + std::to_string(cx);
        field(reply, "y", cy);
        if (!cell.visible || !ru::isValidCell(cx, cy)) {
            reply += ",\"shrouded\":true}";
            continue;
        }
        reply += ",\"shrouded\":false";
        field(reply, "height", cell.height);
        char land[28];
        ru::typeText(cell.land, land);
        field(reply, "land", land);
        reply += cell.passable ? ",\"passable\":true" : ",\"passable\":false";
        field(reply, "ore", cell.ore);
        if (type) reply += cell.placeable ? ",\"placeable\":true" : ",\"placeable\":false";
        reply += '}';
    }
    reply += "]}";
    send(s, reply);
}

// One request line per exchange. Only an action request can enter the executor queue.
void request(RU_Session& s, const std::string& line, const RU_Snapshot& snap, bool stopping, const RU_Host& host) {
    std::vector<std::string> part;
    for (size_t i = 0; i < line.size();) {
        while (i < line.size() && space(line[i])) ++i;
        size_t end = i;
        while (end < line.size() && !space(line[end])) ++end;
        if (end > i) part.push_back(line.substr(i, end - i));
        i = end;
    }
    if (part.empty()) return;
    ++s.requests;
    int id = 0;
    if (part.size() < 2 || !integer(part[0], id) || id < 0) return refuse(s, host, snap, 0, "unknown", "malformed");
    const std::string& op = part[1];
    const char* name = op == "action" || op == "wait" || op == "state" || op == "grid" ? op.c_str() : "unknown";
    if (s.kind != RU_Session::None) // one request, one reply
        return refuse(s, host, snap, id, name, "busy");
    if (op == "state" && part.size() == 2) return describeState(s, id, snap);
    if (op == "grid") return describeGrid(s, id, snap, host, part, stopping);
    if (op == "wait" && part.size() == 3) {
        int frame = 0;
        if (!integer(part[2], frame)) return refuse(s, host, snap, id, "wait", "malformed");
        if (!snap.singlePlayer) return refuse(s, host, snap, id, "wait", "not-single-player");
        if (stopping) return refuse(s, host, snap, id, "wait", "game-exiting");
        s.kind = RU_Session::Wait;
        s.id = id;
        s.waitFrame = frame;
        return;
    }
    if (op == "action" && part.size() == 6) {
        RU_Action a{};
        if (part[2].size() > RU_MAX_VERB || part[3].size() > RU_MAX_ARG || !integer(part[4], a.x) ||
            !integer(part[5], a.y))
            return refuse(s, host, snap, id, "action", "malformed");
        std::memcpy(a.verb, part[2].data(), part[2].size());
        std::memcpy(a.arg, part[3].data(), part[3].size());
        // The only use restriction: no Action outside a single-player game.
        if (!snap.singlePlayer) return refuse(s, host, snap, id, "action", "not-single-player", &a);
        if (stopping) return refuse(s, host, snap, id, "action", "game-exiting", &a);
        if (s.state == RU_STATE_FINISHED) return refuse(s, host, snap, id, "action", "session-ended", &a);
        if (s.panelDisabled && !snap.inputAllowed) return refuse(s, host, snap, id, "action", "panel-disabled", &a);
        const int taken = RU_Submit(s.context, a.verb, a.arg, a.x, a.y);
        if (taken < 0) return refuse(s, host, snap, id, "action", "malformed");
        if (!taken) return refuse(s, host, snap, id, "action", "busy", &a);
        s.kind = RU_Session::Action;
        s.id = id;
        s.action = a;
        s.ran = false;
        s.failure[0] = 0;
        s.trace.clear();
        s.traceDropped = 0;
        return;
    }
    refuse(s, host, snap, id, name, "malformed");
}

// Accept, read and parse without blocking: the pipe is in PIPE_NOWAIT mode.
void poll(RU_Session& s, const RU_Snapshot& snap, bool stopping, const RU_Host& host) {
    if (!s.connected) {
        if (ConnectNamedPipe(s.pipe, nullptr)) return;
        const DWORD error = GetLastError();
        if (error == ERROR_PIPE_CONNECTED) {
            s.connected = true;
            ++s.connections;
        } else if (error == ERROR_NO_DATA) { // connected and already gone
            DisconnectNamedPipe(s.pipe);
            ConnectNamedPipe(s.pipe, nullptr);
            return;
        } else {
            return;
        }
    }
    char buffer[512];
    DWORD got = 0;
    if (ReadFile(s.pipe, buffer, sizeof buffer, &got, nullptr)) {
        s.in.append(buffer, got);
    } else if (GetLastError() != ERROR_NO_DATA) {
        return drop(s, host, snap);
    }
    for (;;) {
        const size_t end = s.in.find('\n');
        if (end == std::string::npos) {
            if (s.in.size() > lineLimit) { // not a request line: this agent is not speaking the protocol
                ++s.requests;
                refuse(s, host, snap, 0, "unknown", "malformed");
                s.in.clear();
            }
            return;
        }
        const std::string line = s.in.substr(0, end);
        s.in.erase(0, end + 1);
        if (line.size() > lineLimit) {
            ++s.requests;
            refuse(s, host, snap, 0, "unknown", "malformed");
        } else {
            request(s, line, snap, stopping, host);
        }
    }
}
void flush(RU_Session& s, const RU_Host& host, const RU_Snapshot& snap) {
    if (!s.connected || s.out.empty()) return;
    DWORD written = 0;
    if (!WriteFile(s.pipe, s.out.data(), DWORD(s.out.size()), &written, nullptr)) return drop(s, host, snap);
    s.out.erase(0, written); // a full pipe takes the rest on a later paint
}

void __cdecl capture(void* user, const char* text) {
    auto s = static_cast<RU_Session*>(user);
    if (s->kind != RU_Session::Action) return;
    if (s->trace.size() < 256) s->trace.emplace_back(text);
    else ++s->traceDropped;
}

void summarize(RU_Session& s, const RU_Host* host, const char* result) {
    if (s.summarized) return;
    s.summarized = true;
    char text[640];
    std::snprintf(text, sizeof text,
                  "{\n  \"protocol\": %d,\n  \"pid\": %lu,\n  \"result\": \"%s\",\n  \"startFrame\": %d,\n"
                  "  \"endFrame\": %d,\n  \"requests\": %d,\n  \"actions\": %d,\n  \"failed\": %d,\n"
                  "  \"refused\": %d,\n  \"withdrawn\": %d,\n  \"connections\": %d,\n  \"panelDisabled\": %d\n}\n",
                  RU_SESSION_PROTOCOL, s.pid, result, s.startFrame, s.endFrame, s.requests, s.actions, s.failed,
                  s.refused, s.withdrawn, s.connections, s.sawPanelDisabled);
    writeFile(s, L"session.json", text, false);
    if (!host) return;
    std::snprintf(text, sizeof text, "qa session end result=%s actions=%d failed=%d refused=%d", result, s.actions,
                  s.failed, s.refused);
    host->trace(host->user, text);
}

int step(RU_Session& s, const RU_Snapshot& snap, const RU_SessionState* state, const RU_Host& host,
         RU_Result* result) {
    s.panelDisabled = state && state->size >= int(sizeof(RU_SessionState)) && state->panelDisabled ? 1 : 0;
    s.sawPanelDisabled |= s.panelDisabled;
    RU_Signals signals{};
    signals.size = sizeof signals;
    signals.stop = exists(s, L"stop.flag");
    signals.play = s.started || (!signals.stop && exists(s, L"play.flag"));
    signals.ms = static_cast<long long>(GetTickCount64());

    poll(s, snap, signals.stop != 0, host);
    // An Action that ran on an earlier paint and was never described is answered now.
    if (s.kind == RU_Session::Action && s.ran) complete(s, snap);

    if (RU_Step(s.context, &snap, &signals, &host, result)) return -1;
    s.started = result->state != RU_STATE_WAITING;
    s.state = result->state;
    std::memcpy(s.reason, result->reason, sizeof s.reason);
    if (s.started && s.startFrame < 0) s.startFrame = snap.frame;

    if (result->executed && s.kind == RU_Session::Action) {
        s.ran = true;
        s.ranFrame = result->frame;
        s.ranElapsed = result->elapsed;
        s.ranIndex = result->index;
        std::snprintf(s.failure, sizeof s.failure, "%s", RU_Failure(s.context));
        if (result->describe) std::memcpy(s.label, result->label, sizeof s.label);
        else complete(s, snap);
    } else if (s.kind == RU_Session::Action && !s.ran) {
        // It still waits. Say why when it cannot run, instead of letting the agent time out.
        const char* why = signals.stop                                  ? "game-exiting"
                          : !snap.singlePlayer                          ? "not-single-player"
                          : s.state == RU_STATE_FINISHED                ? "session-ended"
                          : s.panelDisabled && !snap.inputAllowed       ? "panel-disabled"
                                                                        : nullptr;
        if (why) {
            withdraw(s, host);
            const RU_Action a = s.action;
            const int id = s.id;
            s.kind = RU_Session::None;
            refuse(s, host, snap, id, "action", why, &a);
        }
    } else if (s.kind == RU_Session::Wait) {
        if (!snap.singlePlayer) {
            s.kind = RU_Session::None;
            refuse(s, host, snap, s.id, "wait", "not-single-player");
        } else if (snap.frame >= s.waitFrame) {
            std::string reply = head(s, s.id, "wait", "ok", "", snap.frame, snap);
            s.kind = RU_Session::None;
            send(s, reply);
        } else if (signals.stop) {
            s.kind = RU_Session::None;
            refuse(s, host, snap, s.id, "wait", "game-exiting");
        }
    }

    if (s.state == RU_STATE_FINISHED && !s.reported) {
        s.reported = true;
        s.endFrame = snap.frame;
        writeFile(s, L"result.txt", std::string(s.reason) + "\r\n", false);
        summarize(s, &host, s.reason);
    }
    flush(s, host, snap);
    return 0;
}
}

RU_API RU_Session* __cdecl RU_SessionOpen(const RU_Host* host, unsigned long long window, unsigned long pid,
                                          int version) noexcept {
    if (!ru::sized(host) || !host->trace) return nullptr;
    RU_Session* s = nullptr;
    try {
        s = new RU_Session;
        s->pid = pid;
        const DWORD n = GetEnvironmentVariableW(RU_BuildMarker(), s->root, 512);
        if (n && n < 512 && exists(*s, L"session.flag")) s->context = RU_CreateSession(version);
        if (s->context) {
            wchar_t name[64];
            swprintf_s(name, L"\\\\.\\pipe\\ra2use-session-%lu", pid);
            // One instance: one agent at a time. Local clients only. No authentication.
            s->pipe = CreateNamedPipeW(name, PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE,
                                       PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_NOWAIT | PIPE_REJECT_REMOTE_CLIENTS,
                                       1, 65536, 4096, 0, nullptr);
        }
        char text[64];
        std::snprintf(text, sizeof text, "%llu %lu\r\n", window, pid);
        if (s->pipe == INVALID_HANDLE_VALUE || !writeFile(*s, L"game.ready", text, false)) {
            RU_SessionClose(s);
            return nullptr;
        }
        RU_Capture(s->context, capture, s);
        std::snprintf(text, sizeof text, "qa session ready pid=%lu", pid);
        host->trace(host->user, text);
        return s;
    } catch (...) {
        RU_SessionClose(s);
        return nullptr;
    }
}

RU_API void __cdecl RU_SessionClose(RU_Session* s) noexcept {
    if (!s) return;
    try {
        // A Session that never finished still leaves its summary.
        if (s->context && s->pipe != INVALID_HANDLE_VALUE) summarize(*s, nullptr, "open");
    } catch (...) {
    }
    if (s->pipe != INVALID_HANDLE_VALUE) {
        DisconnectNamedPipe(s->pipe);
        CloseHandle(s->pipe);
    }
    RU_Destroy(s->context);
    delete s;
}

RU_API int __cdecl RU_SessionStep(RU_Session* s, const RU_Snapshot* snapshot, const RU_SessionState* state,
                                  const RU_Host* host, RU_Result* result) noexcept {
    RU_Snapshot known;
    const int outBytes = ru::resultBytes(result);
    if (!s || !ru::snapshot(snapshot, known) || !ru::sized(host) || !host->trace || !outBytes) return -1;
    try {
        RU_Result full{};
        full.size = sizeof full;
        if (step(*s, known, state, *host, &full)) return -1;
        ru::writeResult(full, result, outBytes);
        return 0;
    } catch (...) {
        return -1;
    }
}

RU_API int __cdecl RU_SessionDescribe(RU_Session* s, const RU_Snapshot* snapshot, const RU_Host* host) noexcept {
    RU_Snapshot known;
    if (!s || !ru::snapshot(snapshot, known) || !RU_Describe(s->context, &known, host)) return 0;
    try {
        // The recorder answers with step-<label>.png.
        writeFile(*s, L"screenshot.request", std::string(s->label) + "\r\n", false);
        if (s->kind == RU_Session::Action && s->ran) {
            complete(*s, known);
            flush(*s, *host, known);
        }
    } catch (...) {
    }
    return 1;
}
