/* RA2-use Action executor: the host interface.
 *
 * A host is any Syringe/YRpp extension that links this code statically into its
 * QA build. Plain data goes in, results come out. No engine pointers and no STL
 * types cross this boundary; only the context survives between calls. Call every
 * function on the game thread.
 *
 * Growing the interface: every struct the host fills starts with `size`. A later
 * version appends fields and callbacks at the end and checks `size` before it
 * reads them. A new Action kind is one more RU_KIND value and one more row in the
 * kind table of ra2use_executor.cpp. Bump RU_ABI only for a change that an
 * existing host cannot survive.
 */
#ifndef RA2USE_EXECUTOR_H
#define RA2USE_EXECUTOR_H

#include <stddef.h>

#ifdef __cplusplus
#define RU_API extern "C"
#define RU_NOEXCEPT noexcept
#else
#define RU_API
#define RU_NOEXCEPT
#endif

/* Version of this interface. Independent of the Python API_VERSION and of any
 * host's own ABI number. */
#define RU_ABI 1

/* Plan limits. */
#define RU_MAX_ACTIONS 512
#define RU_MAX_FRAME 18000
#define RU_MAX_ARG 24
#define RU_MAX_VERB 15

/* Action kinds. Add new kinds at the end. */
enum {
    RU_KIND_UNKNOWN = 0, /* verb not in the table: fails with "bad-action" when executed */
    RU_KIND_SELECT = 1,  /* arg = unit type: select the first own unit of that type */
    RU_KIND_KEY = 2,     /* x = VK + CTRL (512), SHIFT (256), ALT (1024) per arg, y = 0 */
    RU_KIND_MOVE = 3,    /* x,y = screen point for the simulated pointer */
    RU_KIND_CLICK = 4,   /* as move, then the host performs its left release */
    RU_KIND_HOVER = 5,   /* arg = unit type, x,y = cell offset from that unit */
    RU_KIND_MAP = 6,     /* as hover, then the host performs its left release */
    RU_KIND_DUMP = 7,    /* arg = label: describe the state and request a screenshot */
    RU_KIND_END = 8      /* finish the Plan with result "complete" */
};

/* Player-level native Action kinds. Parameters are unit IDs, map cells and type
 * names only: no addresses, no engine calls. Each one is decided on the snapshot
 * first and then handed to one host callback, which revalidates. A refusal ends
 * the Plan with its reason; nothing is retried. Unused numbers must be 0 and an
 * unused arg must be `-`, otherwise the Action fails with "bad-action". */
enum {
    RU_KIND_SELECT_ID = 16,  /* arg = 1..RU_MAX_IDS own unit IDs `11,12`: replace the selection */
    RU_KIND_SELECT_ADD = 17, /* as select-id, but add to the selection */
    RU_KIND_MOVE_TO = 18,    /* x,y = map cell: order the selection to move there */
    RU_KIND_ATTACK_ID = 19,  /* arg = ID of a visible target: order the selection to attack it */
    RU_KIND_PRODUCE = 20,    /* arg = type the player can build now: start producing one */
    RU_KIND_PLACE = 21,      /* arg = building type ready for placement, x,y = map cell */
    RU_KIND_STATE = 22,      /* arg = label: write the structured state to the Trace */
    RU_KIND_DEPLOY = 23,     /* order the current selection to deploy (for example an MCV) */
    RU_KIND_CAMERA = 24,     /* center on a map cell (x,y) or own unit (arg = ID, x=y=0) */
    RU_KIND_STOP = 25,
    RU_KIND_GUARD = 26,
    RU_KIND_SCATTER = 27,
    RU_KIND_ATTACK_MOVE = 28, /* x,y = visible map cell */
    RU_KIND_GROUP_SET = 29,   /* x = group number 0..9 */
    RU_KIND_GROUP_SELECT = 30,
    RU_KIND_SELL = 31,        /* these four take one own building ID in arg */
    RU_KIND_REPAIR = 32,
    RU_KIND_TOGGLE_POWER = 33,
    RU_KIND_PRIMARY = 34,
    RU_KIND_SUSPEND = 35,    /* arg = type currently in production */
    RU_KIND_ABANDON = 36,    /* arg = current, queued or ready type */
    RU_KIND_FIRE_SW = 37     /* arg = ready superweapon type, x,y = visible target cell */
};
#define RU_MAX_IDS 8  /* unit IDs in one select-id or select-add */
#define RU_MAX_CELL 511 /* map cells run from 0 to RU_MAX_CELL on both axes */

/* One Action. In a Plan file it is the line `<at> <verb> <arg> <x> <y>`. */
typedef struct RU_Action {
    int at;                     /* logic frames after the Plan started */
    int kind;                   /* RU_KIND_* resolved from verb */
    char verb[RU_MAX_VERB + 1]; /* as written, NUL-terminated */
    char arg[RU_MAX_ARG + 4];   /* as written, NUL-terminated, "-" when unused */
    int x, y;
} RU_Action;

/* RU_ParsePlan errors. */
enum {
    RU_PLAN_EMPTY = -1,     /* no Action */
    RU_PLAN_MALFORMED = -2, /* a line is not five tokens, or a number is not an int */
    RU_PLAN_TOO_MANY = -3,  /* more than RU_MAX_ACTIONS, or more than capacity */
    RU_PLAN_FRAME = -4,     /* frame outside 0..RU_MAX_FRAME */
    RU_PLAN_ORDER = -5,     /* frames not strictly increasing */
    RU_PLAN_ARG = -6,       /* arg longer than RU_MAX_ARG or verb longer than RU_MAX_VERB */
    RU_PLAN_NO_END = -7     /* last Action is not `end` */
};

typedef struct RU_Unit {
    int id, health, strength;
    char type[28]; /* NUL-terminated game type ID, copied by the host */
    int x, y;      /* map cell */
} RU_Unit;

/* How the player sees the owner of something that is not the player's own. */
enum { RU_SIDE_ALLY = 1, RU_SIDE_ENEMY = 2, RU_SIDE_NEUTRAL = 3 };

/* Something the player can see now and does not own. The host fills the list
 * and is the only filter: nothing under shroud or fog, nothing cloaked or
 * otherwise hidden from the player, and `type` and `side` as they appear to the
 * player (a disguised unit is reported as its disguise). */
typedef struct RU_Target {
    int id, health, strength;
    char type[28]; /* NUL-terminated */
    int x, y;      /* map cell */
    int side;      /* RU_SIDE_* */
} RU_Target;

enum {
    RU_BUILD_AVAILABLE = 0, /* offered on the player's sidebar */
    RU_BUILD_PRODUCING = 1, /* in production or on hold */
    RU_BUILD_READY = 2      /* a finished building waiting to be placed */
};
/* One type the player's sidebar offers now. */
typedef struct RU_Build {
    char type[28]; /* NUL-terminated */
    int state;     /* RU_BUILD_* */
} RU_Build;

typedef struct RU_Text {
    int x, y;
    const char* utf8; /* valid for this call only */
} RU_Text;

typedef struct RU_Cell { int x, y; } RU_Cell;
#define RU_MAX_GRID_RADIUS 12
typedef struct RU_GridCell {
    int visible; /* zero hides every other field, including placeability */
    int height;
    char land[28];
    int passable; /* tracked movement on this terrain, ignoring occupancy */
    int ore; /* 0 for none */
    int placeable; /* whole foundation and proximity, for a ready building only */
} RU_GridCell;

typedef struct RU_Power { int produced, consumed, low; } RU_Power;
typedef struct RU_Viewport {
    int width, height; /* tactical pixels, excluding the sidebar */
    RU_Cell topLeft, bottomRight, center;
} RU_Viewport;

enum { RU_RANK_ROOKIE = 0, RU_RANK_VETERAN = 1, RU_RANK_ELITE = 2 };
typedef struct RU_UnitState {
    char mission[28];
    int targetId; /* current object target, masked unless owned or visible */
    int veterancy; /* RU_RANK_* */
    int ammo; /* -1 when unlimited */
    int group; /* 0..9 or -1 */
} RU_UnitState;

typedef struct RU_Superweapon {
    char type[28];
    int left, recharge; /* logic frames remaining and full charge duration */
    int ready;
} RU_Superweapon;

typedef struct RU_Observation {
    int size; /* sizeof(RU_Observation) */
    RU_Power power;
    RU_Viewport viewport;
    const RU_UnitState* units; /* optional, ownedCount elements in owned order */
    int superweaponCount;
    const RU_Superweapon* superweapons; /* current player's granted weapons only */
} RU_Observation;

/* What the host sees on this paint. Arrays are valid for this call only. */
typedef struct RU_Snapshot {
    int size;         /* sizeof(RU_Snapshot) */
    int frame;        /* current logic frame */
    int singlePlayer; /* 0: not a single-player game. The executor does nothing at all. */
    int inputAllowed; /* 0: the due Action waits (paused, input locked, host not ready) */
    int viewWidth, viewHeight;
    int money;
    const RU_Unit* owned; /* own live units in engine order; "first of type" depends on it */
    int ownedCount;
    const RU_Unit* selected;
    int selectedCount;
    /* Host panel state for `dump`. A host without a panel leaves these 0. */
    int aiming, draws, targetId, targetX, targetY;
    const RU_Text* texts;
    int textCount;
#if defined(_WIN64) || defined(__LP64__)
    /* With 8-byte pointers the first version of this struct ended in four bytes
     * of padding, which a host need not have zeroed. They stay unused, so no
     * field of a later version can be read from them. */
    int reserved64;
#endif
    /* Logical focus. RU_FOCUS_*: whether the game window is the foreground window,
     * reported apart from `inputAllowed`. A host that reports it leaves the
     * foreground out of `inputAllowed`; the executor then runs Actions in the
     * background too and leaves a Trace line when it does. 0 keeps the previous
     * meaning: `inputAllowed` is all the executor knows. */
    int focus;
    /* Since the native Actions. A host that does not fill them leaves them 0.
     * Pointers first, so that this version does not end in padding either. */
    const RU_Target* visible; /* what the player sees and does not own */
    const RU_Build* build;    /* what the player's sidebar offers */
    int visibleCount;
    int buildCount;
    const RU_Observation* observation; /* optional, valid for this snapshot */
} RU_Snapshot;

/* RU_Snapshot.focus. */
enum {
    RU_FOCUS_UNREPORTED = 0, /* the host does not report it; any foreground rule is inside inputAllowed */
    RU_FOCUS_FOREGROUND = 1, /* the game window is the foreground window */
    RU_FOCUS_BACKGROUND = 2  /* another window is in the foreground */
};

/* Where the Actions come from this paint. Kept apart from the snapshot so that a
 * Plan's run directory and a Session can both drive the same executor. */
typedef struct RU_Signals {
    int size;     /* sizeof(RU_Signals) */
    int play;     /* nonzero: the Plan may start; frame 0 is the first allowed frame after this */
    int stop;     /* nonzero: cancel if still running, then leave the game */
    long long ms; /* monotonic milliseconds, used only for the exit fallback */
} RU_Signals;

typedef struct RU_Projection {
    int pointerX, pointerY; /* screen point of the cell */
    int cellX, cellY;       /* cell the host picks at that point */
} RU_Projection;

/* Game-side input events. x,y are client pixels, key is a virtual-key code
 * (1 = left mouse button, 2 = right) or 0 for movement. */
enum { RU_INPUT_MOVE = 1, RU_INPUT_DOWN = 2, RU_INPUT_UP = 3 };

/* Callbacks. Each one revalidates on the engine side. A callback may be null;
 * an Action that needs it then fails with "unsupported". */
typedef struct RU_Host {
    int size; /* sizeof(RU_Host) */
    void* user;
    /* One Trace line, without the host's prefix and line ending. Required. */
    void (__cdecl* trace)(void* user, const char* text);
    /* Replace the selection with own unit `id`. 1 selected, 0 not selectable now,
     * -1 the selection did not take effect. */
    int (__cdecl* select)(void* user, int id);
    /* Project a cell to the screen and pick there. 1 picked, `out` is complete.
     * 0 the cell is not on screen. -1 on screen (pointerX, pointerY set) but
     * nothing visible can be picked there. */
    int (__cdecl* project)(void* user, int cellX, int cellY, RU_Projection* out);
    /* Queue the engine's own exit for the current player. 1 if queued. */
    int (__cdecl* queueExit)(void* user);
    /* Native Actions. The executor has already checked the snapshot; the host
     * checks again on the engine side and must refuse what the player could not
     * do. Every ID is the engine's unique object ID, never a pointer. */
    /* Select own units `ids`; `add` = 0 replaces the selection, 1 adds to it.
     * 1 selected, 0 one of them is not selectable now, -1 it did not take effect. */
    int (__cdecl* selectUnits)(void* user, const int* ids, int count, int add);
    /* Order the current selection to move to a cell. Returns RU_ORDER_*. */
    int (__cdecl* orderMove)(void* user, int cellX, int cellY);
    /* Order the current selection to attack a visible object. Returns RU_ORDER_*. */
    int (__cdecl* orderAttack)(void* user, int targetId);
    /* Start producing one `type` for the current player. Returns RU_ORDER_*. */
    int (__cdecl* produce)(void* user, const char* type);
    /* Place the finished building `type` at a cell. Returns RU_ORDER_*. */
    int (__cdecl* place)(void* user, const char* type, int cellX, int cellY);
    /* Order the current selection to deploy. Returns RU_ORDER_*. */
    int (__cdecl* deploy)(void* user);
    /* Center on a visible cell (id=0) or a live own unit (id>0, x=y=0). Returns RU_ORDER_*. */
    int (__cdecl* camera)(void* user, int id, int x, int y);
    /* STOP, GUARD, SCATTER or ATTACK_MOVE on the current own selection.
     * Only ATTACK_MOVE takes a cell. Returns RU_ORDER_*. */
    int (__cdecl* combat)(void* user, int kind, int x, int y);
    /* GROUP_SET replaces the numbered group with the own selection.
     * GROUP_SELECT recalls its live own members. Returns RU_ORDER_*. */
    int (__cdecl* group)(void* user, int kind, int number);
    /* SELL, REPAIR, TOGGLE_POWER or PRIMARY. Returns RU_ORDER_*. */
    int (__cdecl* building)(void* user, int kind, int id);
    /* SUSPEND or ABANDON one named sidebar order. Returns RU_ORDER_*. */
    int (__cdecl* production)(void* user, int kind, const char* type);
    /* Fire a ready superweapon of the current player. Returns RU_ORDER_*. */
    int (__cdecl* fireSuperweapon)(void* user, const char* type, int x, int y);
    /* Optional. Deliver virtual input directly to the game during RU_Step.
     * Legacy hosts that consume RU_Result instead leave this null. */
    void (__cdecl* input)(void* user, int event, int key, int x, int y);
    /* Read-only. Fill (2*radius+1)^2 zeroed cells in row-major order centered
     * on x,y. Type is null or a ready building to recheck. Returns RU_ORDER_*.
     * Leave out-of-map, shrouded and fogged cells invisible. */
    int (__cdecl* grid)(void* user, int x, int y, int radius, const char* type, RU_GridCell* cells);
} RU_Host;

/* Answers of the order callbacks. Any other value counts as RU_ORDER_REFUSED. */
enum {
    RU_ORDER_ACCEPTED = 1,     /* issued on this logic frame; its effect is not claimed */
    RU_ORDER_REFUSED = 0,      /* the engine would not let the player do this: "refused" */
    RU_ORDER_NOT_OWNED = -1,   /* a unit involved is not the player's: "not-owned" */
    RU_ORDER_NOT_VISIBLE = -2, /* the target is hidden from the player: "not-visible" */
    RU_ORDER_NOT_READY = -3    /* the superweapon is charging or on hold: "not-ready" */
};

/* Size of a struct up to and including `field`. A struct the host fills starts
 * with `size`; a field is read only when that size covers it. */
#define RU_SIZE_THROUGH(type, field) ((int)(offsetof(type, field) + sizeof(((type*)0)->field)))

enum { RU_STATE_WAITING = 0, RU_STATE_PLAYING = 1, RU_STATE_FINISHED = 2 };

/* What the host applies after RU_Step. Keep the latest one until the next step. */
typedef struct RU_Result {
    int size;               /* sizeof(RU_Result), set by the host */
    int active;             /* 1: the executor owns pointer and key; ignore the real mouse and keyboard */
    int key;                /* base virtual key down this logic frame, 0 = none. See RU_Host.input for modifiers. */
    int pointerX, pointerY; /* simulated pointer */
    int release;            /* 1: perform the host's left release now */
    int describe;           /* 1: call RU_Describe after the host's own step on this paint */
    int closeWindow;        /* 1: the queued exit did not end the game; close the window */
    int state;              /* RU_STATE_* */
    char reason[32];        /* when finished: "complete" or why it stopped */
    int executed;           /* 1: an Action ran in this step; the fields below describe it */
    int index;              /* its position in the Plan */
    int due;                /* its Plan frame */
    int elapsed;            /* frames since the Plan started when it ran */
    int frame;              /* logic frame on which it ran */
    char label[28];         /* label of the `dump` to describe */
} RU_Result;

typedef struct RU_Context RU_Context;

/* Every binary linked to the executor carries this UTF-16 build marker.
 * It names the run directory environment variable. The launcher and
 * cmake/CheckTrace.cmake both check for the marker in the Control DLL. */
RU_API const wchar_t* __cdecl RU_BuildMarker(void) RU_NOEXCEPT;

/* Parse Plan text (ASCII, any whitespace between tokens). Returns the number of
 * Actions, or an RU_PLAN_* error. `actions` may be null to validate only. */
RU_API int __cdecl RU_ParsePlan(const char* text, RU_Action* actions, int capacity) RU_NOEXCEPT;

/* Returns null for a version other than RU_ABI or an invalid Plan. */
RU_API RU_Context* __cdecl RU_Create(const char* plan, int version) RU_NOEXCEPT;
RU_API void __cdecl RU_Destroy(RU_Context* context) RU_NOEXCEPT;
RU_API int __cdecl RU_ActionCount(const RU_Context* context) RU_NOEXCEPT;

/* Call once per paint, before the host's own step. At most one Action per logic
 * frame. Returns 0, or -1 for invalid arguments (nothing is done).
 *
 * Trace lines written here: `qa play`, `qa action=<verb> arg=<arg> due=<frame>
 * elapsed=<frames>` before each Action runs, `qa projection ...`, `qa finished
 * result=<reason>` once, `qa exit queued=<0|1>` once and `qa exit
 * fallback=window-close`. Verification depends on these bytes. With a host
 * that reports `focus`: `qa focus foreground=0` on the first logic frame the
 * run proceeds in the background and `qa focus foreground=1` when the
 * foreground is back.
 *
 * Reasons: complete, cancel, not-selectable, selection-failed,
 * projection-failed, outside-view, bad-action, unsupported. */
RU_API int __cdecl RU_Step(RU_Context* context, const RU_Snapshot* snapshot, const RU_Signals* signals,
                           const RU_Host* host, RU_Result* result) RU_NOEXCEPT;

/* Call after the host's own step when the result says `describe`, with a fresh
 * snapshot. Writes the `dump` Trace lines. Returns 1 if it wrote them. */
RU_API int __cdecl RU_Describe(RU_Context* context, const RU_Snapshot* snapshot, const RU_Host* host) RU_NOEXCEPT;

/* Structured state query: what the player sees on this snapshot, as one line of
 * JSON (ASCII, NUL-terminated). It needs no context, so a Plan and a Session can
 * both use it.
 *
 *   {"frame":n,"money":n,
 *    "owned":[{"id":n,"type":"..","x":n,"y":n,"health":n,"strength":n,"selected":bool}],
 *    "selected":[id],
 *    "visible":[{"id":n,"type":"..","x":n,"y":n,"health":n,"strength":n,"side":"ally|enemy|neutral"}],
 *    "build":[{"type":"..","state":"available|producing|ready"}]}
 *
 * It holds only what the host put into the snapshot; `visible` and `build` are
 * empty for a host that does not fill them. An observation adds power, viewport
 * and superweapons, and (with units) mission, targetId, veterancy, ammo and group
 * to each owned unit. Requires single player. Returns the length needed without
 * the terminator, or -1 for an unusable snapshot. At most `capacity - 1`
 * characters are written; `out` may be null to ask for the length. */
RU_API int __cdecl RU_State(const RU_Snapshot* snapshot, char* out, int capacity) RU_NOEXCEPT;

/* ---- Run directory: the Plan's file handshake with the launcher and recorder ----
 *
 * The launcher names the Evidence directory via the variable returned by
 * RU_BuildMarker(). This layer reads plan.txt, play.flag and stop.flag and
 * writes game.ready, result.txt and screenshot.request. It is plain Win32 and
 * holds the QA build marker, so link it into every QA build. */
typedef struct RU_Run RU_Run;

/* Call once, when the game window belongs to this process and thread. `window`
 * is the window handle as a number. Returns null when the variable is unset or
 * the Plan is unusable; do not try again in this game. Writes game.ready and the
 * Trace line `qa ready pid=<pid> actions=<n>`. */
RU_API RU_Run* __cdecl RU_RunOpen(const RU_Host* host, unsigned long long window, unsigned long pid,
                                  int version) RU_NOEXCEPT;
RU_API void __cdecl RU_RunClose(RU_Run* run) RU_NOEXCEPT;
/* As RU_Step and RU_Describe; `signals` come from the run directory. */
RU_API int __cdecl RU_RunStep(RU_Run* run, const RU_Snapshot* snapshot, const RU_Host* host,
                              RU_Result* result) RU_NOEXCEPT;
RU_API int __cdecl RU_RunDescribe(RU_Run* run, const RU_Snapshot* snapshot, const RU_Host* host) RU_NOEXCEPT;

#endif
