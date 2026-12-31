// RA2-use Action executor: the structured state query. Host-independent: no
// engine headers, no Win32, no file access.
//
// The host supplies visible appearances. Selections and targets are limited
// to IDs present in that list or in the player's own objects.
#include "ra2use_native.h"
#include <cstdarg>
#include <cstdio>

namespace {
// Appends within the capacity and keeps counting beyond it.
struct Writer {
    char* out;
    int capacity, length = 0;
    void put(char c) {
        if (out && length < capacity - 1) out[length] = c;
        ++length;
    }
    void text(const char* s) {
        while (*s) put(*s++);
    }
    void number(int value) {
        char digits[16];
        std::snprintf(digits, sizeof digits, "%d", value);
        text(digits);
    }
    void field(const char* name, int value, bool first = false) {
        if (!first) put(',');
        put('"');
        text(name);
        text("\":");
        number(value);
    }
    void name(const char* key, const char* value) {
        put(',');
        put('"');
        text(key);
        text("\":\"");
        text(value);
        put('"');
    }
    void cell(const char* key, RU_Cell c) {
        text(",\"");
        text(key);
        text("\":{");
        field("x", c.x, true);
        field("y", c.y);
        put('}');
    }
    void end() {
        if (out && capacity > 0) out[length < capacity ? length : capacity - 1] = 0;
    }
};

const char* sideName(int side) {
    return side == RU_SIDE_ALLY ? "ally" : side == RU_SIDE_ENEMY ? "enemy" : "neutral";
}
const char* buildName(int state) {
    return state == RU_BUILD_READY ? "ready" : state == RU_BUILD_PRODUCING ? "producing" : "available";
}
bool selected(const RU_Snapshot& s, int id) {
    for (int i = 0; i < s.selectedCount; ++i)
        if (s.selected[i].id == id) return true;
    return false;
}
bool knownToPlayer(const RU_Snapshot& s, int id) { return ru::owns(s, id) || ru::sees(s, id) != nullptr; }
int knownTarget(const RU_Snapshot& s, int id) { return id > 0 && knownToPlayer(s, id) ? id : 0; }
const char* rankName(int rank) {
    return rank == RU_RANK_ELITE ? "elite" : rank == RU_RANK_VETERAN ? "veteran" : "rookie";
}
// Fields the host's snapshot does not cover were zeroed by ru::snapshot.
int buildCount(const RU_Snapshot& s) { return s.build && s.buildCount > 0 ? s.buildCount : 0; }
int superweaponCount(const RU_Snapshot& s) {
    return ru::sized(s.observation) && s.observation->superweapons ? s.observation->superweaponCount : 0;
}
bool usable(const RU_Snapshot* s) {
    return s->ownedCount >= 0 && (!s->ownedCount || s->owned) && s->selectedCount >= 0 &&
           (!s->selectedCount || s->selected);
}
}

int ru::knownSelectedCount(const RU_Snapshot& s) noexcept {
    int count = 0;
    for (int i = 0; i < s.selectedCount; ++i)
        if (knownToPlayer(s, s.selected[i].id)) ++count;
    return count;
}

// A type ID as it may appear in the Trace and in JSON: letters, digits, `_`, `.`
// and `-`. Anything else the host supplied becomes `?`, so a name can neither
// break the format nor forge a field that scenario checks count.
void ru::typeText(const char* type, char out[28]) noexcept {
    int i = 0;
    for (; i < 27 && type[i]; ++i) {
        const char c = type[i];
        out[i] = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '.' ||
                         c == '-'
                     ? c
                     : '?';
    }
    out[i] = 0;
}

RU_API int __cdecl RU_State(const RU_Snapshot* snapshot, char* out, int capacity) noexcept {
    RU_Snapshot s;
    if (!ru::snapshot(snapshot, s) || !s.singlePlayer || !usable(&s) || capacity < 0) return -1;
    Writer w{out, capacity};
    char type[28];
    w.put('{');
    w.field("frame", s.frame, true);
    w.field("money", s.money);
    w.text(",\"owned\":[");
    for (int i = 0; i < s.ownedCount; ++i) {
        const RU_Unit& u = s.owned[i];
        ru::typeText(u.type, type);
        w.text(i ? ",{" : "{");
        w.field("id", u.id, true);
        w.name("type", type);
        w.field("x", u.x);
        w.field("y", u.y);
        w.field("health", u.health);
        w.field("strength", u.strength);
        w.text(selected(s, u.id) ? ",\"selected\":true" : ",\"selected\":false");
        if (ru::sized(s.observation) && s.observation->units) {
            const auto& state = s.observation->units[i];
            ru::typeText(state.mission, type);
            w.name("mission", type);
            w.field("targetId", knownTarget(s, state.targetId));
            w.name("veterancy", rankName(state.veterancy));
            w.field("ammo", state.ammo);
            w.field("group", state.group);
        }
        w.put('}');
    }
    w.text("],\"selected\":[");
    bool firstSelected = true;
    for (int i = 0; i < s.selectedCount; ++i) {
        const int id = s.selected[i].id;
        if (!knownToPlayer(s, id)) continue;
        if (!firstSelected) w.put(',');
        w.number(id);
        firstSelected = false;
    }
    w.text("],\"visible\":[");
    for (int i = 0, n = ru::visibleCount(s); i < n; ++i) {
        const RU_Target& t = s.visible[i];
        ru::typeText(t.type, type);
        w.text(i ? ",{" : "{");
        w.field("id", t.id, true);
        w.name("type", type);
        w.field("x", t.x);
        w.field("y", t.y);
        w.field("health", t.health);
        w.field("strength", t.strength);
        w.name("side", sideName(t.side));
        w.put('}');
    }
    w.text("],\"build\":[");
    for (int i = 0, n = buildCount(s); i < n; ++i) {
        ru::typeText(s.build[i].type, type);
        w.text(i ? ",{\"type\":\"" : "{\"type\":\"");
        w.text(type);
        w.put('"');
        w.name("state", buildName(s.build[i].state));
        w.put('}');
    }
    w.put(']');
    if (ru::sized(s.observation)) {
        const auto& power = s.observation->power;
        w.text(",\"power\":{");
        w.field("produced", power.produced, true);
        w.field("consumed", power.consumed);
        w.text(power.low ? ",\"low\":true}" : ",\"low\":false}");
        const auto& v = s.observation->viewport;
        w.text(",\"viewport\":{");
        w.field("width", v.width, true);
        w.field("height", v.height);
        w.cell("topLeft", v.topLeft);
        w.cell("bottomRight", v.bottomRight);
        w.cell("center", v.center);
        w.text("},\"superweapons\":[");
        for (int i = 0, n = superweaponCount(s); i < n; ++i) {
            const auto& sw = s.observation->superweapons[i];
            ru::typeText(sw.type, type);
            w.text(i ? ",{\"type\":\"" : "{\"type\":\"");
            w.text(type);
            w.put('"');
            w.field("left", sw.left);
            w.field("recharge", sw.recharge);
            w.text(sw.ready ? ",\"ready\":true}" : ",\"ready\":false}");
        }
        w.put(']');
    }
    w.put('}');
    w.end();
    return w.length;
}

// The `state` Action: the same content as RU_State, as Trace lines.
const char* ru::state(const RU_Action& a, const RU_Snapshot& s, const RU_Host& host) noexcept {
    if (!usable(&s)) return "bad-action";
    const int visible = ru::visibleCount(s), build = buildCount(s), sel = knownSelectedCount(s);
    char type[28];
    ru::trace(host, "qa state=%s money=%d owned=%d selected=%d visible=%d build=%d", a.arg, s.money, s.ownedCount,
              sel, visible, build);
    if (ru::sized(s.observation)) {
        const auto& p = s.observation->power;
        const auto& v = s.observation->viewport;
        ru::trace(host, "qa power produced=%d drain=%d low=%d", p.produced, p.consumed, p.low);
        ru::trace(host, "qa viewport width=%d height=%d topLeft=%d,%d bottomRight=%d,%d center=%d,%d",
                  v.width, v.height, v.topLeft.x, v.topLeft.y, v.bottomRight.x, v.bottomRight.y, v.center.x, v.center.y);
    }
    for (int i = 0; i < s.ownedCount; ++i) {
        const RU_Unit& u = s.owned[i];
        ru::typeText(u.type, type);
        char details[160]{};
        if (ru::sized(s.observation) && s.observation->units) {
            const auto& state = s.observation->units[i];
            char mission[28];
            ru::typeText(state.mission, mission);
            std::snprintf(details, sizeof details, " mission=%s targetId=%d veterancy=%s ammo=%d group=%d",
                          mission, knownTarget(s, state.targetId), rankName(state.veterancy), state.ammo, state.group);
        }
        ru::trace(host, "qa own=%s id=%d cell=%d,%d hp=%d max=%d selected=%d%s", type, u.id, u.x, u.y, u.health,
                  u.strength, selected(s, u.id) ? 1 : 0, details);
    }
    for (int i = 0; i < visible; ++i) {
        const RU_Target& t = s.visible[i];
        ru::typeText(t.type, type);
        ru::trace(host, "qa seen=%s id=%d cell=%d,%d hp=%d max=%d side=%s", type, t.id, t.x, t.y, t.health, t.strength,
                  sideName(t.side));
    }
    for (int i = 0; i < build; ++i) {
        ru::typeText(s.build[i].type, type);
        ru::trace(host, "qa offer=%s state=%s", type, buildName(s.build[i].state));
    }
    for (int i = 0, n = superweaponCount(s); i < n; ++i) {
        const auto& sw = s.observation->superweapons[i];
        ru::typeText(sw.type, type);
        ru::trace(host, "qa sw=%s left=%d recharge=%d ready=%d", type, sw.left, sw.recharge, sw.ready);
    }
    return nullptr;
}
