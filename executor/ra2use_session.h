/* RA2-use Session: the game-side end of the local channel.
 *
 * A Session is a live one-to-one exchange in which an agent sends one Action at
 * a time and reads the result. This layer owns the channel and feeds the Action
 * executor of ra2use_executor.h; it runs no Action itself and knows no Action
 * kind. Plain Win32, no engine headers. Call every function on the game thread.
 * Nothing here blocks: the channel is polled once per paint.
 *
 * See ra2use_session.cpp and the Python Session client for protocol details.
 */
#ifndef RA2USE_SESSION_H
#define RA2USE_SESSION_H

#include "ra2use_executor.h"

/* Version of the message exchange, sent in every reply. */
#define RU_SESSION_PROTOCOL 1

/* ---- Feeding the executor one Action at a time ----
 *
 * Implemented in ra2use_executor.cpp. A Session context runs through RU_Step and
 * RU_Describe like a Plan: same kind table, same timing rules, same Trace lines.
 * Differences: an Action is due on the frame it runs on (`due` == `elapsed`,
 * `index` counts the Actions that ran), and a failed Action does not end the
 * Session. It leaves `qa failed result=<reason>` and is never retried. */

/* Returns null for a version other than RU_ABI. */
RU_API RU_Context* __cdecl RU_CreateSession(int version) RU_NOEXCEPT;
/* Hand over the next Action. It runs on the next logic frame on which a Plan
 * Action could run. Returns 1 if taken, 0 if another Action still waits, the
 * context has finished or is not a Session, RU_PLAN_ARG or RU_PLAN_MALFORMED if
 * verb or arg is not one printable ASCII token (no `=`, quote or backslash)
 * within the Plan limits. */
RU_API int __cdecl RU_Submit(RU_Context* context, const char* verb, const char* arg, int x, int y) RU_NOEXCEPT;
/* Take back the Action that still waits. Returns 1 if there was one. */
RU_API int __cdecl RU_Withdraw(RU_Context* context) RU_NOEXCEPT;
/* Why the last Action that ran failed, "" if it did not fail. */
RU_API const char* __cdecl RU_Failure(const RU_Context* context) RU_NOEXCEPT;

/* Also hand every Trace line this context writes to `sink` (null: stop). The
 * Session uses it to return the lines of an Action in its reply. */
RU_API void __cdecl RU_Capture(RU_Context* context, void (__cdecl* sink)(void* user, const char* text),
                               void* user) RU_NOEXCEPT;

/* ---- The channel ----
 *
 * A byte-mode named pipe `\\.\pipe\ra2use-session-<pid>`, one instance, local
 * clients only, no authentication. One agent at a time; when it disconnects the
 * next one may connect. The Session uses the same Evidence directory
 * convention as a Plan (see RU_BuildMarker() in ra2use_executor.h):
 * it reads session.flag, play.flag and stop.flag and writes game.ready,
 * screenshot.request, session.jsonl (one line per Action that ran), result.txt
 * and session.json (the summary, when the Session ends). */
typedef struct RU_Session RU_Session;

/* What the Session reports besides the snapshot. Append new fields at the end. */
typedef struct RU_SessionState {
    int size;          /* sizeof(RU_SessionState) */
    int panelDisabled; /* nonzero: the host disabled its panel after a fault */
} RU_SessionState;

/* Call once, when the game window belongs to this process and thread, before
 * RU_RunOpen. Returns null when the run directory has no session.flag (try
 * RU_RunOpen then) or the channel cannot be created. Writes game.ready and the
 * Trace line `qa session ready pid=<pid>`. */
RU_API RU_Session* __cdecl RU_SessionOpen(const RU_Host* host, unsigned long long window, unsigned long pid,
                                          int version) RU_NOEXCEPT;
RU_API void __cdecl RU_SessionClose(RU_Session* session) RU_NOEXCEPT;
/* As RU_Step: once per paint, before the host's own step; apply `result` the
 * same way. Polls the channel without blocking. `state` may be null. */
RU_API int __cdecl RU_SessionStep(RU_Session* session, const RU_Snapshot* snapshot, const RU_SessionState* state,
                                  const RU_Host* host, RU_Result* result) RU_NOEXCEPT;
/* As RU_Describe: after the host's own step when the result says `describe`. */
RU_API int __cdecl RU_SessionDescribe(RU_Session* session, const RU_Snapshot* snapshot,
                                      const RU_Host* host) RU_NOEXCEPT;

#endif
