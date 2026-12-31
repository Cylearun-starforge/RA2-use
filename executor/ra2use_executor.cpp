// RA2-use Action executor. Host-independent: no engine headers, no Win32, no
// file access. See ra2use_executor.h for the interface.
#include "ra2use_executor.h"
#include "ra2use_native.h"
#include <climits>
#include <cstddef>
#include <cstdarg>
#include <cstdio>
#include <cstring>
#include <iterator>
#include <new>
#include <string_view>

namespace {
// Trace of the QA build itself. Installers refuse a DLL that contains this
// UTF-16 string and staging requires it, so it must stay in every binary that
// links the executor. It is also the name of the run directory variable.
const wchar_t marker[] = L"COMMANDLINK_QA_RUN";
}

struct RU_Context {
    RU_Action actions[RU_MAX_ACTIONS];
    int count = 0, index = 0;
    int start = -1, last = -1; // logic frame the Plan started on, last frame stepped
    int key = 0, pointerX = 200, pointerY = 200;
    bool release = false, describe = false, finished = false, exiting = false, closed = false;
    long long exitAt = 0;
    char reason[32]{};
    char label[28]{};
    const wchar_t* marker = nullptr;
    // Session: Actions arrive one at a time (ra2use_session.h). `actions[0]` is the
    // one that waits; a failed Action is reported in `failure` and the Session goes on.
    bool session = false, pending = false, failing = false;
    int ran = 0;
    char failure[32]{};
    void (__cdecl* sink)(void*, const char*) = nullptr; // RU_Capture
    void* sinkUser = nullptr;
    bool background = false; // the last traced focus state
};

namespace {
struct Step {
    RU_Context& c;
    const RU_Action& action;
    const RU_Snapshot& snapshot;
    const RU_Host& host;
};

// A Session reads back the Trace lines of the Action it sent (RU_Capture). Set
// for the length of one RU_Step or RU_Describe; game thread only.
const RU_Context* capturing = nullptr;
struct Capture {
    explicit Capture(const RU_Context* c) { capturing = c; }
    ~Capture() { capturing = nullptr; }
};

// No retry: the first failure ends the Plan and stays in the Evidence.
void finish(RU_Context& c, const RU_Host& host, const char* reason) {
    if (c.finished) return;
    c.key = 0;
    c.release = false;
    if (c.failing) { // a Session reports the failed Action and goes on; still no retry
        c.failing = false;
        std::snprintf(c.failure, sizeof c.failure, "%s", reason);
        ru::trace(host, "qa failed result=%s", reason);
        return;
    }
    c.finished = true;
    std::snprintf(c.reason, sizeof c.reason, "%s", reason);
    ru::trace(host, "qa finished result=%s", reason);
}

// First own unit of that type, in the engine order the host supplied.
const RU_Unit* find(const RU_Snapshot& s, const char* type) {
    for (int i = 0; i < s.ownedCount; ++i)
        if (ru::sameType(s.owned[i].type, type)) return &s.owned[i];
    return nullptr;
}

void runEnd(Step& s) {
    if (!ru::isUnused(s.action.arg) || s.action.x || s.action.y) return finish(s.c, s.host, "bad-action");
    s.c.failing = false;
    finish(s.c, s.host, "complete");
}
void runSelect(Step& s) {
    if (!ru::isValidTypeName(s.action.arg) || s.action.x || s.action.y) return finish(s.c, s.host, "bad-action");
    const RU_Unit* unit = find(s.snapshot, s.action.arg);
    if (!unit) return finish(s.c, s.host, "not-selectable");
    if (!s.host.select) return finish(s.c, s.host, "unsupported");
    const int selected = s.host.select(s.host.user, unit->id);
    if (selected == 0) finish(s.c, s.host, "not-selectable");
    else if (selected < 0) finish(s.c, s.host, "selection-failed");
}
void input(const RU_Host& host, const RU_Context& c, int event, int key) {
    if (host.size >= RU_SIZE_THROUGH(RU_Host, input) && host.input)
        host.input(host.user, event, key, c.pointerX, c.pointerY);
}
// The game packs Ctrl, Shift and Alt into the high bits of a hotkey.
struct Modifier { int flag, key; std::string_view name; };
constexpr Modifier modifiers[] = {{0x200, 17, "CTRL"}, {0x100, 16, "SHIFT"}, {0x400, 18, "ALT"}};

// Reject mismatched labels or modifier bits before dispatch, also for raw
// Session requests which did not pass through the Plan compiler.
bool validKey(std::string_view name, int code) {
    if (code <= 0 || code > 0x7ff) return false;
    for (const auto& mod : modifiers) {
        if (code == mod.key) return name == mod.name;
        if (code & mod.flag) {
            if (!name.starts_with(mod.name) || name.size() <= mod.name.size() || name[mod.name.size()] != '+')
                return false;
            name.remove_prefix(mod.name.size() + 1);
        }
    }
    const int key = code & 255;
    if ((key >= 'A' && key <= 'Z') || (key >= '0' && key <= '9')) return name.size() == 1 && name[0] == key;
    if (key >= 112 && key <= 123) {
        char label[4]{};
        std::snprintf(label, sizeof label, "F%d", key - 111);
        return name == label;
    }
    return (key == 2 && name == "RIGHT") || (key == 9 && name == "TAB") || (key == 13 && name == "ENTER") ||
           (key == 27 && name == "ESC") || (key == 32 && name == "SPACE");
}

void runKey(Step& s) {
    if (!validKey(s.action.arg, s.action.x) || s.action.y)
        return finish(s.c, s.host, "bad-action");
    s.c.key = s.action.x;
    for (const auto& mod : modifiers)
        if (s.c.key & mod.flag) input(s.host, s.c, RU_INPUT_DOWN, mod.key);
    input(s.host, s.c, RU_INPUT_DOWN, s.c.key & 255);
}
void runDump(Step& s) {
    if (!ru::isValidLabel(s.action.arg) || s.action.x || s.action.y) return finish(s.c, s.host, "bad-action");
    s.c.describe = true;
    std::snprintf(s.c.label, sizeof s.c.label, "%s", s.action.arg);
}
bool project(Step& s, RU_Projection& p) {
    const RU_Unit* unit = find(s.snapshot, s.action.arg);
    if (!unit || !s.host.project) return false;
    if (!ru::isValidCell(unit->x, unit->y) || s.action.x < -RU_MAX_CELL || s.action.x > RU_MAX_CELL ||
        s.action.y < -RU_MAX_CELL || s.action.y > RU_MAX_CELL) return false;
    const int x = unit->x + s.action.x, y = unit->y + s.action.y;
    if (!ru::isValidCell(x, y)) return false;
    const int picked = s.host.project(s.host.user, x, y, &p);
    if (picked <= 0) return false;
    ru::trace(s.host, "qa projection expected=%d,%d actual=%d,%d mouse=%d,%d", x, y, p.cellX, p.cellY,
              p.pointerX, p.pointerY);
    return p.cellX == x && p.cellY == y;
}
// move, click, hover and map: place the simulated pointer inside the view.
void runPointer(Step& s) {
    const int kind = s.action.kind;
    RU_Projection point{};
    if (kind == RU_KIND_HOVER || kind == RU_KIND_MAP) {
        if (!ru::isValidTypeName(s.action.arg)) return finish(s.c, s.host, "bad-action");
        if (!s.host.project && find(s.snapshot, s.action.arg)) return finish(s.c, s.host, "unsupported");
        if (!project(s, point)) return finish(s.c, s.host, "projection-failed");
    } else {
        if (!ru::isUnused(s.action.arg)) return finish(s.c, s.host, "bad-action");
        point.pointerX = s.action.x;
        point.pointerY = s.action.y;
    }
    if (point.pointerX < 0 || point.pointerY < 32 || point.pointerX >= s.snapshot.viewWidth ||
        point.pointerY >= s.snapshot.viewHeight)
        return finish(s.c, s.host, "outside-view");
    s.c.pointerX = point.pointerX;
    s.c.pointerY = point.pointerY;
    s.c.release = kind == RU_KIND_CLICK || kind == RU_KIND_MAP;
    input(s.host, s.c, RU_INPUT_MOVE, 0);
    if (s.c.release) {
        input(s.host, s.c, RU_INPUT_DOWN, 1);
        input(s.host, s.c, RU_INPUT_UP, 1);
    }
}
// The player-level native Actions live in ra2use_native.cpp.
void runNative(Step& s) {
    if (const char* reason = ru::native(s.action, s.snapshot, s.host)) finish(s.c, s.host, reason);
}

// The one table of Action kinds. A new kind is a new row and its function.
struct Kind {
    const char* verb;
    int kind;
    void (*run)(Step&);
};
const Kind kinds[] = {
    {"select", RU_KIND_SELECT, runSelect}, {"key", RU_KIND_KEY, runKey},
    {"move", RU_KIND_MOVE, runPointer},    {"click", RU_KIND_CLICK, runPointer},
    {"hover", RU_KIND_HOVER, runPointer},  {"map", RU_KIND_MAP, runPointer},
    {"dump", RU_KIND_DUMP, runDump},       {"end", RU_KIND_END, runEnd},
    {"select-id", RU_KIND_SELECT_ID, runNative},
    {"select-add", RU_KIND_SELECT_ADD, runNative},
    {"move-to", RU_KIND_MOVE_TO, runNative},
    {"attack-id", RU_KIND_ATTACK_ID, runNative},
    {"produce", RU_KIND_PRODUCE, runNative},
    {"place", RU_KIND_PLACE, runNative},
    {"state", RU_KIND_STATE, runNative},
    {"deploy", RU_KIND_DEPLOY, runNative},
    {"camera", RU_KIND_CAMERA, runNative},
    {"stop", RU_KIND_STOP, runNative},
    {"guard", RU_KIND_GUARD, runNative},
    {"scatter", RU_KIND_SCATTER, runNative},
    {"attack-move", RU_KIND_ATTACK_MOVE, runNative},
    {"group-set", RU_KIND_GROUP_SET, runNative},
    {"group-select", RU_KIND_GROUP_SELECT, runNative},
    {"sell", RU_KIND_SELL, runNative},
    {"repair", RU_KIND_REPAIR, runNative},
    {"toggle-power", RU_KIND_TOGGLE_POWER, runNative},
    {"primary", RU_KIND_PRIMARY, runNative},
    {"suspend", RU_KIND_SUSPEND, runNative},
    {"abandon", RU_KIND_ABANDON, runNative},
    {"fire-sw", RU_KIND_FIRE_SW, runNative},
};
const Kind* kindOf(int kind) {
    for (const Kind& k : kinds)
        if (k.kind == kind) return &k;
    return nullptr;
}

bool space(char c) { return c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\v' || c == '\f'; }
bool token(const char*& p, const char*& begin, size_t& length) {
    while (space(*p)) ++p;
    if (!*p) return false;
    begin = p;
    while (*p && !space(*p)) ++p;
    length = size_t(p - begin);
    return true;
}
bool integer(const char* text, size_t length, int& out) {
    size_t i = 0;
    const bool negative = text[0] == '-';
    if (text[0] == '-' || text[0] == '+') i = 1;
    if (i == length || length - i > 10) return false;
    long long value = 0;
    for (; i < length; ++i) {
        if (text[i] < '0' || text[i] > '9') return false;
        value = value * 10 + (text[i] - '0');
    }
    if (negative) value = -value;
    if (value < INT_MIN || value > INT_MAX) return false;
    out = int(value);
    return true;
}

void advance(RU_Context& c, const RU_Snapshot& s, const RU_Signals& signals, const RU_Host& host, RU_Result& r) {
    if (c.key && (signals.stop || s.frame != c.last)) {
        input(host, c, RU_INPUT_UP, c.key & 255);
        for (auto mod = std::rbegin(modifiers); mod != std::rend(modifiers); ++mod)
            if (c.key & mod->flag) input(host, c, RU_INPUT_UP, mod->key);
        c.key = 0;
    }
    if (signals.stop) {
        if (!c.finished) finish(c, host, "cancel");
        if (!c.exiting) {
            c.exiting = true;
            c.exitAt = signals.ms;
            const int queued = host.queueExit && host.queueExit(host.user) ? 1 : 0;
            ru::trace(host, "qa exit queued=%d", queued);
        } else if (signals.ms - c.exitAt >= 5000) {
            ru::trace(host, "qa exit fallback=window-close");
            c.closed = true;
            r.closeWindow = 1;
        }
        return;
    }
    if (s.frame == c.last) return; // at most one Action per logic frame
    c.last = s.frame;
    if (c.finished || !s.inputAllowed) return;
    if (c.start < 0) {
        if (!signals.play) return;
        c.start = s.frame;
        ru::trace(host, "qa play");
    }
    // Logical focus: the foreground is not a condition. Leave a Trace when the
    // run proceeds without it, and when it is back.
    if (s.focus != RU_FOCUS_UNREPORTED && (s.focus == RU_FOCUS_BACKGROUND) != c.background) {
        c.background = !c.background;
        ru::trace(host, "qa focus foreground=%d", c.background ? 0 : 1);
    }
    if (c.session) {
        if (!c.pending) return;
        c.pending = false;
        c.actions[0].at = s.frame - c.start; // a Session Action is due on the frame it runs on
        c.index = 0;
        c.count = 1;
        c.failure[0] = 0;
        c.failing = true;
    }
    if (c.index >= c.count || s.frame - c.start < c.actions[c.index].at) return;
    const RU_Action& action = c.actions[c.index];
    r.executed = 1;
    r.index = c.index++;
    if (c.session) r.index = c.ran++;
    r.due = action.at;
    r.elapsed = s.frame - c.start;
    r.frame = s.frame;
    // Written before the Action runs, so a fault inside it still leaves a Trace.
    ru::trace(host, "qa action=%s arg=%s due=%d elapsed=%d", action.verb, action.arg, action.at, r.elapsed);
    Step step{c, action, s, host};
    if (const Kind* kind = kindOf(action.kind)) kind->run(step);
    else finish(c, host, "bad-action");
    c.failing = false;
}

// One token that cannot imitate another Trace field: printable ASCII without
// `=`, quote and backslash.
int tokenLength(const char* text, size_t limit) {
    if (!text || !text[0]) return RU_PLAN_MALFORMED;
    size_t n = 0;
    for (; text[n]; ++n) {
        const char ch = text[n];
        if (ch <= ' ' || ch > '~' || ch == '=' || ch == '"' || ch == '\\') return RU_PLAN_MALFORMED;
        if (n >= limit) return RU_PLAN_ARG;
    }
    return int(n);
}
}

// ---- Session feed (declared in ra2use_session.h) ----

RU_API RU_Context* __cdecl RU_CreateSession(int version) noexcept {
    if (version != RU_ABI) return nullptr;
    RU_Context* c = new (std::nothrow) RU_Context;
    if (!c) return nullptr;
    c->session = true;
    c->marker = RU_BuildMarker();
    return c;
}

RU_API void __cdecl RU_Capture(RU_Context* c, void (__cdecl* sink)(void*, const char*), void* user) noexcept {
    if (!c) return;
    c->sink = sink;
    c->sinkUser = user;
}

RU_API int __cdecl RU_Submit(RU_Context* c, const char* verb, const char* arg, int x, int y) noexcept {
    if (!c || !c->session || c->pending || c->finished || c->exiting) return 0;
    const int verbCheck = tokenLength(verb, RU_MAX_VERB), argCheck = tokenLength(arg, RU_MAX_ARG);
    if (verbCheck < 0) return verbCheck;
    if (argCheck < 0) return argCheck;
    const size_t verbLength = size_t(verbCheck), argLength = size_t(argCheck);
    RU_Action a{};
    std::memcpy(a.verb, verb, verbLength);
    std::memcpy(a.arg, arg, argLength);
    a.x = x;
    a.y = y;
    for (const Kind& k : kinds)
        if (!std::strcmp(k.verb, a.verb)) a.kind = k.kind;
    c->actions[0] = a;
    c->pending = true;
    return 1;
}

RU_API int __cdecl RU_Withdraw(RU_Context* c) noexcept {
    if (!c || !c->pending) return 0;
    c->pending = false;
    return 1;
}

RU_API const char* __cdecl RU_Failure(const RU_Context* c) noexcept { return c ? c->failure : ""; }

// Where every Trace line leaves the executor: to the host, and to the Session
// that reads back the lines of the Action it sent.
void ru::emit(const RU_Host& host, const char* text) noexcept {
    host.trace(host.user, text);
    if (capturing && capturing->sink) capturing->sink(capturing->sinkUser, text);
}

void ru::trace(const RU_Host& host, const char* format, ...) noexcept {
    char text[512];
    va_list args;
    va_start(args, format);
    std::vsnprintf(text, sizeof text, format, args);
    va_end(args);
    ru::emit(host, text);
}

bool ru::sameType(const char* a, const char* b) noexcept {
    for (int i = 0; i < 28; ++i) {
        char x = a[i], y = b[i];
        if (x >= 'A' && x <= 'Z') x += 'a' - 'A';
        if (y >= 'A' && y <= 'Z') y += 'a' - 'A';
        if (x != y) return false;
        if (!x) return true;
    }
    return true;
}

// The one size rule for snapshots. The struct grows at the end, one version at a
// time. Copy the versions the host's `size` covers completely and leave the rest
// zero, so a field the host does not know reads as "not reported". Bytes of a
// version the host covers only in part are never read.
bool ru::snapshot(const RU_Snapshot* in, RU_Snapshot& out) noexcept {
    // Where each version of the struct ends: the first one, Logical focus, the
    // native Actions, the observations. No version ends in padding, so a
    // later field cannot lie inside bytes an older host left uninitialised.
    const int first = int(offsetof(RU_Snapshot, focus));
    const int ends[] = {first, RU_SIZE_THROUGH(RU_Snapshot, focus), RU_SIZE_THROUGH(RU_Snapshot, buildCount),
                        int(sizeof(RU_Snapshot))};
    static_assert(sizeof(RU_Snapshot) == size_t(RU_SIZE_THROUGH(RU_Snapshot, observation)),
                  "RU_Snapshot ends in padding: the next field appended would lie inside it");
    if (!in || in->size < first) return false;
    int known = first;
    for (const int end : ends)
        if (in->size >= end) known = end;
    out = RU_Snapshot{};
    std::memcpy(&out, in, size_t(known));
    // A stale panel lock must not reveal a target that just left sight. A
    // ground-only cursor (targetId == 0) remains a legitimate player input.
    if (out.singlePlayer && out.targetId && (!out.owned || !ru::owns(out, out.targetId)) && !ru::sees(out, out.targetId))
        out.targetId = out.targetX = out.targetY = 0;
    return true;
}

RU_API const wchar_t* __cdecl RU_BuildMarker(void) noexcept { return marker; }

RU_API int __cdecl RU_ParsePlan(const char* text, RU_Action* actions, int capacity) noexcept {
    if (!text) return RU_PLAN_EMPTY;
    int count = 0, previous = -1;
    bool ended = false;
    const char* p = text;
    for (;;) {
        const char* part[5];
        size_t length[5];
        if (!token(p, part[0], length[0])) break;
        for (int i = 1; i < 5; ++i)
            if (!token(p, part[i], length[i])) return RU_PLAN_MALFORMED;
        RU_Action a{};
        if (!integer(part[0], length[0], a.at) || !integer(part[3], length[3], a.x) ||
            !integer(part[4], length[4], a.y))
            return RU_PLAN_MALFORMED;
        if (count >= RU_MAX_ACTIONS || (actions && count >= capacity)) return RU_PLAN_TOO_MANY;
        if (a.at < 0 || a.at > RU_MAX_FRAME) return RU_PLAN_FRAME;
        if (length[1] > RU_MAX_VERB || length[2] > RU_MAX_ARG) return RU_PLAN_ARG;
        if (count && previous >= a.at) return RU_PLAN_ORDER;
        std::memcpy(a.verb, part[1], length[1]);
        std::memcpy(a.arg, part[2], length[2]);
        for (const Kind& k : kinds)
            if (!std::strcmp(k.verb, a.verb)) a.kind = k.kind;
        ended = a.kind == RU_KIND_END;
        previous = a.at;
        if (actions) actions[count] = a;
        ++count;
    }
    if (!count) return RU_PLAN_EMPTY;
    return ended ? count : RU_PLAN_NO_END;
}

RU_API RU_Context* __cdecl RU_Create(const char* plan, int version) noexcept {
    if (version != RU_ABI) return nullptr;
    RU_Context* c = new (std::nothrow) RU_Context;
    if (!c) return nullptr;
    c->count = RU_ParsePlan(plan, c->actions, RU_MAX_ACTIONS);
    if (c->count <= 0) {
        delete c;
        return nullptr;
    }
    c->marker = RU_BuildMarker();
    return c;
}

RU_API void __cdecl RU_Destroy(RU_Context* context) noexcept { delete context; }

RU_API int __cdecl RU_ActionCount(const RU_Context* context) noexcept { return context ? context->count : 0; }

RU_API int __cdecl RU_Step(RU_Context* c, const RU_Snapshot* snapshot, const RU_Signals* signals,
                           const RU_Host* host, RU_Result* result) noexcept {
    RU_Snapshot known;
    const int outBytes = ru::resultBytes(result);
    if (!c || !ru::snapshot(snapshot, known) || !ru::sized(signals) || !ru::sized(host) || !outBytes || !host->trace)
        return -1;
    snapshot = &known;
    if (snapshot->ownedCount < 0 || (snapshot->ownedCount && !snapshot->owned)) return -1;
    RU_Result r{};
    const Capture capture(c);
    r.size = sizeof r;
    r.index = r.due = r.elapsed = r.frame = -1;
    c->release = c->describe = false;
    if (!c->closed && snapshot->singlePlayer) advance(*c, *snapshot, *signals, *host, r);
    r.active = !c->closed;
    r.key = c->key & 255;
    r.pointerX = c->pointerX;
    r.pointerY = c->pointerY;
    r.release = c->release;
    r.describe = c->describe;
    r.state = c->finished ? RU_STATE_FINISHED : c->start >= 0 ? RU_STATE_PLAYING : RU_STATE_WAITING;
    std::memcpy(r.reason, c->reason, sizeof r.reason);
    if (c->describe) std::memcpy(r.label, c->label, sizeof r.label);
    ru::writeResult(r, result, outBytes);
    return 0;
}

RU_API int __cdecl RU_Describe(RU_Context* c, const RU_Snapshot* s, const RU_Host* host) noexcept {
    RU_Snapshot known;
    if (!c || !ru::snapshot(s, known) || !ru::sized(host) || !host->trace) return 0;
    s = &known;
    if (!s->singlePlayer || s->ownedCount < 0 || (s->ownedCount && !s->owned) ||
        s->selectedCount < 0 || (s->selectedCount && !s->selected) || s->textCount < 0 ||
        (s->textCount && !s->texts))
        return 0;
    if (c->closed || c->start < 0 || c->finished || !c->describe) return 0;
    const Capture capture(c);
    c->describe = false;
    ru::trace(*host, "qa dump=%s money=%d selected=%d aiming=%d draws=%d cursor=%d,%d target=%d cell=%d,%d", c->label,
              s->money, ru::knownSelectedCount(*s), s->aiming, s->draws, c->pointerX, c->pointerY, s->targetId, s->targetX,
              s->targetY);
    auto describe = [&](const auto& u) {
        char type[28];
        ru::typeText(u.type, type);
        ru::trace(*host, "qa unit=%s id=%d cell=%d,%d hp=%d max=%d", type, u.id, u.x, u.y, u.health, u.strength);
    };
    for (int i = 0; i < s->selectedCount; ++i) {
        const RU_Unit& u = s->selected[i];
        if (ru::owns(*s, u.id)) describe(u);
        else if (const auto* visible = ru::sees(*s, u.id)) describe(*visible);
    }
    for (int i = 0; i < s->textCount; ++i) {
        const RU_Text& t = s->texts[i];
        if (t.utf8 && t.utf8[0]) ru::trace(*host, "qa textpos=%d,%d text=%s", t.x, t.y, t.utf8);
    }
    return 1;
}
