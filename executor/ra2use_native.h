// Internal to the Action executor: player-level native Actions and shared helpers.
#ifndef RA2USE_NATIVE_H
#define RA2USE_NATIVE_H

#include "ra2use_executor.h"
#include <cstring>

namespace ru {
// Runs one native Action against the
// snapshot and the host. Returns null when it was accepted, otherwise the reason
// the Plan ends with. Writes the Action's own Trace lines.
const char* native(const RU_Action& action, const RU_Snapshot& snapshot, const RU_Host& host) noexcept;
// The `state` Action (ra2use_state.cpp): the content of RU_State as Trace lines.
const char* state(const RU_Action& action, const RU_Snapshot& snapshot, const RU_Host& host) noexcept;
// The one size rule for snapshots (ra2use_executor.cpp): copies the versions of
// the struct that the host's `size` covers and zeroes the rest. False for a
// snapshot shorter than the first version.
bool snapshot(const RU_Snapshot* in, RU_Snapshot& out) noexcept;
// Where every Trace line leaves the executor (ra2use_executor.cpp): to the host,
// and to a Session that reads back the lines of the Action it sent.
void emit(const RU_Host& host, const char* text) noexcept;
void trace(const RU_Host& host, const char* format, ...) noexcept;

// Shared snapshot and token predicates.
bool sameType(const char* a, const char* b) noexcept;
inline bool isUnused(const char* arg) noexcept { return arg[0] == '-' && !arg[1]; }
inline bool isValidCell(int x, int y) noexcept {
    return x >= 0 && x <= RU_MAX_CELL && y >= 0 && y <= RU_MAX_CELL;
}
bool isValidTypeName(const char* arg) noexcept;
bool isValidLabel(const char* arg) noexcept;
inline int visibleCount(const RU_Snapshot& s) noexcept {
    return s.visible && s.visibleCount > 0 ? s.visibleCount : 0;
}
bool owns(const RU_Snapshot& s, int id) noexcept;
const RU_Target* sees(const RU_Snapshot& s, int id) noexcept;
int knownSelectedCount(const RU_Snapshot& s) noexcept;
const RU_Build* offered(const RU_Snapshot& s, const char* type) noexcept;

// A host-supplied type ID reduced to the characters a type ID may have.
void typeText(const char* type, char out[28]) noexcept;

template <typename T> inline bool sized(const T* value) noexcept {
    return value && value->size >= int(sizeof(T));
}
// RU_Host has grown since RU_ABI 1; callbacks beyond the host's `size` are never read.
inline bool sized(const RU_Host* value) noexcept {
    return value && value->size >= RU_SIZE_THROUGH(RU_Host, queueExit);
}
// Version-clamped size rule for RU_Result: returns the covered version byte
// count, or 0 when shorter than the minimal host fields (`closeWindow`).
inline int resultBytes(const RU_Result* out) noexcept {
    const int first = RU_SIZE_THROUGH(RU_Result, closeWindow);
    const int ends[] = {first, int(sizeof(RU_Result))};
    static_assert(sizeof(RU_Result) == size_t(RU_SIZE_THROUGH(RU_Result, label)),
                  "RU_Result ends in padding: the next field appended would lie inside it");
    if (!out || out->size < first) return 0;
    int known = first;
    for (const int end : ends)
        if (out->size >= end) known = end;
    return known;
}
inline void writeResult(RU_Result src, RU_Result* out, int bytes) noexcept {
    src.size = out->size;
    std::memcpy(out, &src, size_t(bytes));
}
}

#endif
