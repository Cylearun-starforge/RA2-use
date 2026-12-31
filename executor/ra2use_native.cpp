// RA2-use Action executor: player-level native Actions. Host-independent: no
// engine headers, no Win32, no file access.
//
// Every rule that can be decided on data is decided here, on the snapshot the
// host supplied: the player orders only own units, and only at what the player
// can see. The host callback then revalidates on the engine side.
#include "ra2use_native.h"
#include <cstring>

bool ru::owns(const RU_Snapshot& s, int id) noexcept {
    for (int i = 0; i < s.ownedCount; ++i)
        if (s.owned[i].id == id) return true;
    return false;
}

// What the player sees and does not own. A host built before the native Actions
// has no such list: the fields read as zero and nothing is visible.
const RU_Target* ru::sees(const RU_Snapshot& s, int id) noexcept {
    for (int i = 0, n = ru::visibleCount(s); i < n; ++i)
        if (s.visible[i].id == id) return &s.visible[i];
    return nullptr;
}

// A game type ID as a Plan can carry it: letters, digits, `_`, `.` and `-` (not `-` alone).
bool ru::isValidTypeName(const char* arg) noexcept {
    if (ru::isUnused(arg) || !arg[0]) return false;
    for (const char* p = arg; *p; ++p) {
        const char c = *p;
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '.' ||
              c == '-'))
            return false;
    }
    return true;
}

// A label for the Trace and screenshots: letters, digits, `_` and `-` (not `-` alone).
bool ru::isValidLabel(const char* arg) noexcept { return ru::isValidTypeName(arg) && !std::strchr(arg, '.'); }

const RU_Build* ru::offered(const RU_Snapshot& s, const char* type) noexcept {
    if (!s.build) return nullptr;
    for (int i = 0; i < s.buildCount; ++i)
        if (ru::sameType(s.build[i].type, type)) return &s.build[i];
    return nullptr;
}

namespace {
// A callback appended after RU_ABI 1 exists only when the host's struct covers it.
#define RU_CALLBACK(host, name) ((host).size >= RU_SIZE_THROUGH(RU_Host, name) ? (host).name : nullptr)

// `11,12`: 1..RU_MAX_IDS distinct positive IDs in canonical decimal. 0 if not.
int parseIds(const char* arg, int ids[RU_MAX_IDS]) {
    int count = 0;
    for (const char* p = arg;;) {
        if (count == RU_MAX_IDS || *p < '1' || *p > '9') return 0;
        long long value = 0;
        for (; *p >= '0' && *p <= '9'; ++p)
            if ((value = value * 10 + (*p - '0')) > 0x7fffffff) return 0;
        for (int i = 0; i < count; ++i)
            if (ids[i] == int(value)) return 0;
        ids[count++] = int(value);
        if (!*p) return count;
        if (*p++ != ',') return 0;
    }
}

const char* select(const RU_Action& a, const RU_Snapshot& s, const RU_Host& host) {
    int ids[RU_MAX_IDS];
    const int count = parseIds(a.arg, ids);
    if (!count || a.x || a.y) return "bad-action";
    const auto callback = RU_CALLBACK(host, selectUnits);
    if (!callback) return "unsupported";
    const char* reason = nullptr;
    // Own units only. An ID that is neither own nor visible is unknown: the
    // answer must not tell whether something hidden has that ID.
    for (int i = 0; i < count && !reason; ++i)
        if (!ru::owns(s, ids[i])) reason = ru::sees(s, ids[i]) ? "not-owned" : "unknown-id";
    if (!reason) {
        const int answer = callback(host.user, ids, count, a.kind == RU_KIND_SELECT_ADD);
        if (answer < 0) reason = "selection-failed";
        else if (answer != 1) reason = "not-selectable";
    }
    ru::trace(host, "qa native=%s units=%s result=%s", a.verb, a.arg, reason ? reason : "accepted");
    return reason;
}

int selectedCount(const RU_Snapshot& s) { return s.selected && s.selectedCount > 0 ? s.selectedCount : 0; }
// Orders go to the current selection, which must be the player's own units.
const char* selectionReason(const RU_Snapshot& s) {
    const int count = selectedCount(s);
    if (!count) return "no-selection";
    for (int i = 0; i < count; ++i)
        if (!ru::owns(s, s.selected[i].id)) return "not-owned";
    return nullptr;
}
// The host revalidates on the engine side. Its refusal is reported as it is.
const char* orderReason(int answer) {
    switch (answer) {
    case RU_ORDER_ACCEPTED:
        return nullptr;
    case RU_ORDER_NOT_OWNED:
        return "not-owned";
    case RU_ORDER_NOT_VISIBLE:
        return "not-visible";
    case RU_ORDER_NOT_READY:
        return "not-ready";
    }
    return "refused";
}
const char* outcome(const char* reason) { return reason ? reason : "accepted"; }

const char* ownObjectReason(const RU_Snapshot& s, int id) {
    if (ru::owns(s, id)) return nullptr;
    return ru::sees(s, id) ? "not-owned" : "unknown-id";
}

const char* camera(const RU_Action& a, const RU_Snapshot& s, const RU_Host& host) {
    int ids[RU_MAX_IDS]{};
    if (ru::isUnused(a.arg)) {
        if (!ru::isValidCell(a.x, a.y)) return "bad-action";
    } else if (parseIds(a.arg, ids) != 1 || a.x || a.y) return "bad-action";
    const auto callback = RU_CALLBACK(host, camera);
    if (!callback) return "unsupported";
    const int id = ids[0];
    const char* reason = id ? ownObjectReason(s, id) : nullptr;
    if (!reason) reason = orderReason(callback(host.user, id, a.x, a.y));
    if (id) ru::trace(host, "qa native=camera target=%d result=%s", id, outcome(reason));
    else ru::trace(host, "qa native=camera cell=%d,%d result=%s", a.x, a.y, outcome(reason));
    return reason;
}

const char* combat(const RU_Action& a, const RU_Snapshot& s, const RU_Host& host) {
    const bool cell = a.kind == RU_KIND_ATTACK_MOVE;
    if (!ru::isUnused(a.arg) || (cell ? !ru::isValidCell(a.x, a.y) : (a.x || a.y))) return "bad-action";
    const auto callback = RU_CALLBACK(host, combat);
    if (!callback) return "unsupported";
    const char* reason = selectionReason(s);
    if (!reason) reason = orderReason(callback(host.user, a.kind, a.x, a.y));
    if (cell)
        ru::trace(host, "qa native=%s units=%d cell=%d,%d result=%s", a.verb, selectedCount(s), a.x, a.y, outcome(reason));
    else
        ru::trace(host, "qa native=%s units=%d result=%s", a.verb, selectedCount(s), outcome(reason));
    return reason;
}

const char* group(const RU_Action& a, const RU_Snapshot& s, const RU_Host& host) {
    if (!ru::isUnused(a.arg) || a.x < 0 || a.x > 9 || a.y) return "bad-action";
    const auto callback = RU_CALLBACK(host, group);
    if (!callback) return "unsupported";
    const char* reason = a.kind == RU_KIND_GROUP_SET ? selectionReason(s) : nullptr;
    if (!reason) reason = orderReason(callback(host.user, a.kind, a.x));
    ru::trace(host, "qa native=%s group=%d result=%s", a.verb, a.x, outcome(reason));
    return reason;
}

const char* building(const RU_Action& a, const RU_Snapshot& s, const RU_Host& host) {
    int ids[RU_MAX_IDS];
    if (parseIds(a.arg, ids) != 1 || a.x || a.y) return "bad-action";
    const auto callback = RU_CALLBACK(host, building);
    if (!callback) return "unsupported";
    const char* reason = ownObjectReason(s, ids[0]);
    if (!reason) reason = orderReason(callback(host.user, a.kind, ids[0]));
    ru::trace(host, "qa native=%s target=%d result=%s", a.verb, ids[0], outcome(reason));
    return reason;
}

const char* move(const RU_Action& a, const RU_Snapshot& s, const RU_Host& host) {
    if (!ru::isUnused(a.arg) || !ru::isValidCell(a.x, a.y)) return "bad-action";
    const auto callback = RU_CALLBACK(host, orderMove);
    if (!callback) return "unsupported";
    const char* reason = selectionReason(s);
    if (!reason) reason = orderReason(callback(host.user, a.x, a.y));
    ru::trace(host, "qa native=%s units=%d cell=%d,%d result=%s", a.verb, selectedCount(s), a.x, a.y, outcome(reason));
    return reason;
}
const char* attack(const RU_Action& a, const RU_Snapshot& s, const RU_Host& host) {
    int ids[RU_MAX_IDS];
    if (parseIds(a.arg, ids) != 1 || a.x || a.y) return "bad-action";
    const auto callback = RU_CALLBACK(host, orderAttack);
    if (!callback) return "unsupported";
    const char* reason = selectionReason(s);
    // Only what the player sees can be a target. An ID outside the visible list
    // is refused the same way whether it is in the fog or does not exist.
    if (!reason && ru::owns(s, ids[0])) reason = "own-target";
    if (!reason && !ru::sees(s, ids[0])) reason = "not-visible";
    if (!reason) reason = orderReason(callback(host.user, ids[0]));
    ru::trace(host, "qa native=%s units=%d target=%d result=%s", a.verb, selectedCount(s), ids[0], outcome(reason));
    return reason;
}

const char* production(const RU_Action& a, const RU_Snapshot& s, const RU_Host& host) {
    if (!ru::isValidTypeName(a.arg) || a.x || a.y) return "bad-action";
    const auto callback = RU_CALLBACK(host, production);
    if (!callback) return "unsupported";
    const RU_Build* build = ru::offered(s, a.arg);
    const char* reason = build ? nullptr : "not-buildable";
    if (build && build->state != RU_BUILD_PRODUCING &&
        !(a.kind == RU_KIND_ABANDON && build->state == RU_BUILD_READY))
        reason = "not-producing";
    if (!reason) reason = orderReason(callback(host.user, a.kind, build->type));
    char type[28];
    ru::typeText(build ? build->type : a.arg, type);
    ru::trace(host, "qa native=%s type=%s result=%s", a.verb, type, outcome(reason));
    return reason;
}

const char* produce(const RU_Action& a, const RU_Snapshot& s, const RU_Host& host) {
    if (!ru::isValidTypeName(a.arg) || a.x || a.y) return "bad-action";
    const auto callback = RU_CALLBACK(host, produce);
    if (!callback) return "unsupported";
    const RU_Build* build = ru::offered(s, a.arg);
    const char* reason = build ? nullptr : "not-buildable";
    if (!reason) reason = orderReason(callback(host.user, build->type));
    char type[28];
    ru::typeText(build ? build->type : a.arg, type);
    ru::trace(host, "qa native=%s type=%s result=%s", a.verb, type, outcome(reason));
    return reason;
}
const char* place(const RU_Action& a, const RU_Snapshot& s, const RU_Host& host) {
    if (!ru::isValidTypeName(a.arg) || !ru::isValidCell(a.x, a.y)) return "bad-action";
    const auto callback = RU_CALLBACK(host, place);
    if (!callback) return "unsupported";
    const RU_Build* build = ru::offered(s, a.arg);
    const char* reason = !build ? "not-buildable" : build->state != RU_BUILD_READY ? "not-ready" : nullptr;
    if (!reason) reason = orderReason(callback(host.user, build->type, a.x, a.y));
    char type[28];
    ru::typeText(build ? build->type : a.arg, type);
    ru::trace(host, "qa native=%s type=%s cell=%d,%d result=%s", a.verb, type, a.x, a.y, outcome(reason));
    return reason;
}
const char* fireSuperweapon(const RU_Action& a, const RU_Snapshot& s, const RU_Host& host) {
    if (!ru::isValidTypeName(a.arg) || !ru::isValidCell(a.x, a.y)) return "bad-action";
    const auto callback = RU_CALLBACK(host, fireSuperweapon);
    if (!callback) return "unsupported";
    const char* reason = nullptr;
    if (ru::sized(s.observation)) {
        // A complete observation lists all granted weapons. Older hosts validate in the callback.
        reason = "not-owned";
        const auto& view = *s.observation;
        for (int i = 0; view.superweapons && i < view.superweaponCount; ++i) {
            const auto& weapon = view.superweapons[i];
            if (!ru::sameType(weapon.type, a.arg)) continue;
            reason = weapon.ready ? nullptr : "not-ready";
            break;
        }
    }
    if (!reason) reason = orderReason(callback(host.user, a.arg, a.x, a.y));
    ru::trace(host, "qa native=fire-sw type=%s cell=%d,%d result=%s", a.arg, a.x, a.y, outcome(reason));
    return reason;
}

const char* deploy(const RU_Action& a, const RU_Snapshot& s, const RU_Host& host) {
    if (!ru::isUnused(a.arg) || a.x || a.y) return "bad-action";
    const auto callback = RU_CALLBACK(host, deploy);
    if (!callback) return "unsupported";
    const char* reason = selectionReason(s);
    if (!reason) reason = orderReason(callback(host.user));
    ru::trace(host, "qa native=%s units=%d result=%s", a.verb, selectedCount(s), outcome(reason));
    return reason;
}
}

const char* ru::native(const RU_Action& a, const RU_Snapshot& s, const RU_Host& host) noexcept {
    switch (a.kind) {
    case RU_KIND_SELECT_ID:
    case RU_KIND_SELECT_ADD:
        return select(a, s, host);
    case RU_KIND_MOVE_TO:
        return move(a, s, host);
    case RU_KIND_ATTACK_ID:
        return attack(a, s, host);
    case RU_KIND_PRODUCE:
        return produce(a, s, host);
    case RU_KIND_PLACE:
        return place(a, s, host);
    case RU_KIND_DEPLOY:
        return deploy(a, s, host);
    case RU_KIND_CAMERA:
        return camera(a, s, host);
    case RU_KIND_STOP:
    case RU_KIND_GUARD:
    case RU_KIND_SCATTER:
    case RU_KIND_ATTACK_MOVE:
        return combat(a, s, host);
    case RU_KIND_GROUP_SET:
    case RU_KIND_GROUP_SELECT:
        return group(a, s, host);
    case RU_KIND_SELL:
    case RU_KIND_REPAIR:
    case RU_KIND_TOGGLE_POWER:
    case RU_KIND_PRIMARY:
        return building(a, s, host);
    case RU_KIND_SUSPEND:
    case RU_KIND_ABANDON:
        return production(a, s, host);
    case RU_KIND_FIRE_SW:
        return fireSuperweapon(a, s, host);
    case RU_KIND_STATE:
        if (!ru::isValidLabel(a.arg) || a.x || a.y) return "bad-action";
        return ru::state(a, s, host);
    }
    return "bad-action";
}
