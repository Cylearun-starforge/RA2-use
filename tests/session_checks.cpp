// Checks of the Session through its interface, with a fake host. No game.
//
//   session_checks.exe [work-dir]            run the checks (work-dir holds scratch run directories)
//   session_checks.exe --game <run-dir> ...  be a fake game for the Python checks (see session_game.inl)
#include "../executor/ra2use_session.h"
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

namespace {
namespace fs = std::filesystem;
using Lines = std::vector<std::string>;
int passed = 0;
void expect(bool ok, const char* what) {
    if (!ok) {
        std::printf("FAILED: %s\n", what);
        std::exit(1);
    }
    ++passed;
}

// The fake host: records Trace lines with the frame they were written on and
// answers the callbacks from plain fields.
struct Game {
    Lines lines; // "<frame> <text>"
    std::vector<RU_Unit> owned, selected;
    std::map<int, int> groups; // own ID -> control group
    bool nukeReady = true;
    std::vector<RU_Target> visible; // what the player sees and does not own
    std::vector<RU_Build> build;    // what the sidebar offers
    std::vector<RU_Text> texts;
    int selectAnswer = 1, projectAnswer = 1, exits = 0;
    RU_Snapshot snap{};
    RU_Signals signals{};
    RU_Host host{};
    RU_Result result{};
    RU_Context* context = nullptr;

    static void __cdecl trace(void* user, const char* text) {
        auto game = static_cast<Game*>(user);
        game->lines.push_back(std::to_string(game->snap.frame) + " " + text);
    }
    static int __cdecl select(void* user, int id) {
        auto game = static_cast<Game*>(user);
        if (game->selectAnswer > 0) {
            game->selected.clear();
            for (const auto& u : game->owned)
                if (u.id == id) game->selected.push_back(u);
        }
        return game->selectAnswer;
    }
    // Every cell is on screen at one point and is picked as itself.
    static int __cdecl project(void* user, int x, int y, RU_Projection* out) {
        *out = RU_Projection{640, 360, x, y};
        return static_cast<Game*>(user)->projectAnswer;
    }
    static int __cdecl queueExit(void* user) {
        ++static_cast<Game*>(user)->exits;
        return 1;
    }
    // The native callbacks: selection follows the request, every order is accepted.
    static int __cdecl selectUnits(void* user, const int* ids, int count, int add) {
        auto game = static_cast<Game*>(user);
        if (!add) game->selected.clear();
        for (int i = 0; i < count; ++i)
            for (const auto& u : game->owned)
                if (u.id == ids[i]) game->selected.push_back(u);
        return 1;
    }
    static int __cdecl orderMove(void*, int, int) { return RU_ORDER_ACCEPTED; }
    static int __cdecl orderAttack(void*, int) { return RU_ORDER_ACCEPTED; }
    static int __cdecl produce(void*, const char*) { return RU_ORDER_ACCEPTED; }
    static int __cdecl place(void*, const char*, int, int) { return RU_ORDER_ACCEPTED; }
    static int __cdecl deploy(void*) { return RU_ORDER_ACCEPTED; }
    static int __cdecl grid(void*, int x, int y, int radius, const char* type, RU_GridCell* cells) {
        if (type && std::strcmp(type, "GAPOWR")) return RU_ORDER_NOT_READY;
        for (int cy = y - radius; cy <= y + radius; ++cy) {
            for (int cx = x - radius; cx <= x + radius; ++cx, ++cells) {
                if (cx == 99 && cy == 99) *cells = {0, 7, "SECRET", 1, 9, 1};
                else if (cx == 100 && cy == 99) *cells = {1, 1, "Water", 0, 0, 0};
                else *cells = {1, 3, "Clear", 1, 0, 1};
            }
        }
        return RU_ORDER_ACCEPTED;
    }
    // The fake battlefield has one hidden cell and one initially charged weapon.
    static int __cdecl camera(void*, int, int x, int y) {
        return x == 99 && y == 99 ? RU_ORDER_NOT_VISIBLE : RU_ORDER_ACCEPTED;
    }
    static int __cdecl combat(void*, int, int x, int y) {
        return x == 99 && y == 99 ? RU_ORDER_NOT_VISIBLE : RU_ORDER_ACCEPTED;
    }
    static int __cdecl fireSuperweapon(void* user, const char* type, int x, int y) {
        auto* game = static_cast<Game*>(user);
        if (_stricmp(type, "NukeSpecial")) return RU_ORDER_NOT_OWNED;
        if (!game->nukeReady) return RU_ORDER_NOT_READY;
        if (x == 99 && y == 99) return RU_ORDER_NOT_VISIBLE;
        game->nukeReady = false;
        return RU_ORDER_ACCEPTED;
    }
    static int __cdecl group(void* user, int kind, int number) {
        auto* game = static_cast<Game*>(user);
        if (kind == RU_KIND_GROUP_SET) {
            std::erase_if(game->groups, [number](const auto& entry) { return entry.second == number; });
            for (const auto& u : game->selected) game->groups[u.id] = number;
            return RU_ORDER_ACCEPTED;
        }
        std::vector<RU_Unit> members;
        for (const auto& u : game->owned) {
            const auto it = game->groups.find(u.id);
            if (it != game->groups.end() && it->second == number) members.push_back(u);
        }
        if (members.empty()) return RU_ORDER_REFUSED;
        game->selected = members;
        return RU_ORDER_ACCEPTED;
    }

    Game() {
        snap.size = sizeof snap;
        snap.frame = 100;
        snap.singlePlayer = snap.inputAllowed = 1;
        snap.viewWidth = 1280;
        snap.viewHeight = 720;
        snap.money = 10000;
        signals.size = sizeof signals;
        signals.play = 1;
        host = RU_Host{sizeof host, this, trace, select, project, queueExit};
        host.selectUnits = selectUnits;
        host.orderMove = orderMove;
        host.orderAttack = orderAttack;
        host.produce = produce;
        host.place = place;
        host.deploy = deploy;
        host.camera = camera;
        host.combat = combat;
        host.group = group;
        host.fireSuperweapon = fireSuperweapon;
        host.grid = grid;
        selected.reserve(16); // a selection callback must not move the list the step is reading
        result.size = sizeof result;
    }
    ~Game() { RU_Destroy(context); }
    Game(const Game&) = delete;
    Game& operator=(const Game&) = delete;

    void sync() {
        snap.owned = owned.data();
        snap.ownedCount = int(owned.size());
        snap.selected = selected.data();
        snap.selectedCount = int(selected.size());
        snap.texts = texts.data();
        snap.textCount = int(texts.size());
        snap.visible = visible.data();
        snap.visibleCount = int(visible.size());
        snap.build = build.data();
        snap.buildCount = int(build.size());
    }
    // One paint on each of the next `frames` logic frames, through the executor core.
    void run(int frames) {
        for (int i = 0; i < frames; ++i) {
            sync();
            RU_Step(context, &snap, &signals, &host, &result);
            sync();
            if (result.describe) RU_Describe(context, &snap, &host);
            ++snap.frame;
        }
    }
    int count(const char* part) const {
        int n = 0;
        for (const auto& l : lines) n += l.find(part) != std::string::npos;
        return n;
    }
};
RU_Unit unit(int id, const char* type, int x, int y) {
    RU_Unit u{id, 100, 100, {}, x, y};
    strncpy_s(u.type, type, _TRUNCATE);
    return u;
}

// ---- The executor fed one Action at a time ----

void sessionRunsEachActionOnTheNextLogicFrame() {
    Game game;
    game.context = RU_CreateSession(RU_ABI);
    expect(game.context != nullptr, "a Session context needs no Plan");
    game.run(3); // frames 100..102, nothing to do
    expect(RU_Submit(game.context, "key", "F9", 120, 0) == 1, "the executor takes one Action");
    expect(RU_Submit(game.context, "key", "F10", 121, 0) == 0, "and no second one while the first waits");
    game.run(1);
    expect(game.result.executed == 1 && game.result.frame == 103 && game.result.elapsed == 3 &&
               game.result.due == 3 && game.result.key == 120 && !RU_Failure(game.context)[0],
           "the Action runs on the next logic frame and the result names that frame");
    game.run(4);
    expect(RU_Submit(game.context, "click", "-", 123, 534) == 1, "the next Action is taken after the first ran");
    game.run(1);
    expect(game.result.release == 1 && game.result.pointerX == 123, "a click reaches the host as in a Plan");
    const Lines expected{
        "100 qa play",
        "103 qa action=key arg=F9 due=3 elapsed=3",
        "108 qa action=click arg=- due=8 elapsed=8",
    };
    expect(game.lines == expected, "each Session Action leaves the Trace line of a Plan Action on its frame");
}

void sessionActionWaitsWhileInputIsNotAllowed() {
    Game game;
    game.context = RU_CreateSession(RU_ABI);
    game.run(1);
    game.snap.inputAllowed = 0;
    RU_Submit(game.context, "key", "F9", 120, 0);
    game.run(3);
    expect(game.count("qa action=") == 0 && game.result.executed == 0, "a Session Action waits while input is not allowed");
    expect(RU_Withdraw(game.context) == 1 && RU_Withdraw(game.context) == 0, "a waiting Action can be withdrawn once");
    game.snap.inputAllowed = 1;
    game.run(2);
    expect(game.count("qa action=") == 0, "a withdrawn Action never runs");
}

void failedSessionActionIsReportedAndNotRetried() {
    Game game;
    game.context = RU_CreateSession(RU_ABI);
    RU_Submit(game.context, "select", "AMCV", 0, 0); // no such unit
    game.run(3);
    expect(!std::strcmp(RU_Failure(game.context), "not-selectable") && game.result.state == RU_STATE_PLAYING,
           "a failed Action reports its reason and the Session goes on");
    RU_Submit(game.context, "attack", "E1", 0, 0); // not in the kind table
    game.run(1);
    expect(!std::strcmp(RU_Failure(game.context), "bad-action"), "an unknown verb fails as in a Plan");
    RU_Submit(game.context, "dump", "a.b", 0, 0); // dot is invalid in a screenshot label
    game.run(1);
    expect(!std::strcmp(RU_Failure(game.context), "bad-action") && game.result.describe == 0 &&
               game.result.state == RU_STATE_PLAYING,
           "an invalid dump label fails cleanly without requesting a screenshot");
    RU_Submit(game.context, "end", "bad", 0, 0); // unused arg on end must be '-'
    game.run(1);
    expect(!std::strcmp(RU_Failure(game.context), "bad-action") && game.result.state == RU_STATE_PLAYING,
           "a malformed end Action fails without ending the Session");
    RU_Submit(game.context, "move", "-", 300, 400);
    game.run(1);
    expect(!RU_Failure(game.context)[0] && game.result.pointerX == 300, "the next Action runs and succeeds");
    RU_Submit(game.context, "end", "-", 0, 0);
    game.run(1);
    expect(game.result.state == RU_STATE_FINISHED && !std::strcmp(game.result.reason, "complete") &&
               RU_Submit(game.context, "move", "-", 1, 40) == 0,
           "end finishes the Session and no further Action is taken");
    const Lines expected{
        "100 qa play",
        "100 qa action=select arg=AMCV due=0 elapsed=0",
        "100 qa failed result=not-selectable",
        "103 qa action=attack arg=E1 due=3 elapsed=3",
        "103 qa failed result=bad-action",
        "104 qa action=dump arg=a.b due=4 elapsed=4",
        "104 qa failed result=bad-action",
        "105 qa action=end arg=bad due=5 elapsed=5",
        "105 qa failed result=bad-action",
        "106 qa action=move arg=- due=6 elapsed=6",
        "107 qa action=end arg=- due=7 elapsed=7",
        "107 qa finished result=complete",
    };
    expect(game.lines == expected, "a failure is traced once, without a retry and without ending the Session");
}

void sessionRecallsTheSurvivingGroupMembers() {
    Game game;
    game.context = RU_CreateSession(RU_ABI);
    game.owned = {unit(7, "E1", 58, 70), unit(11, "AMCV", 60, 70), unit(12, "AMCV", 61, 70)};
    auto send = [&](const char* verb, const char* arg, int x, const char* reason) {
        expect(RU_Submit(game.context, verb, arg, x, 0) == 1, "one Session Action accepted");
        game.run(1);
        expect(game.result.executed && game.result.frame == game.snap.frame - 1 &&
                   !std::strcmp(RU_Failure(game.context), reason), verb);
    };
    send("select-id", "7,11", 0, "");
    send("group-set", "-", 3, "");
    send("select-id", "12", 0, "");
    game.owned.erase(game.owned.begin()); // unit 7 was destroyed
    send("group-select", "-", 3, "");
    send("group-select", "-", 4, "refused");
    send("guard", "-", 0, "");
    char state[1024];
    game.sync();
    expect(RU_State(&game.snap, state, sizeof state) > 0 && std::strstr(state, "\"selected\":[11]") &&
               game.count("qa native=group-select group=4 result=refused") == 1 &&
               game.lines.back() == "105 qa native=guard units=1 result=accepted",
           "empty recall fails once and leaves surviving group members selected");
}

void sessionRefusesHiddenTargetsAndChargingWeapons() {
    Game game;
    game.context = RU_CreateSession(RU_ABI);
    auto send = [&](const char* verb, const char* arg, int x, int y, const char* reason) {
        expect(RU_Submit(game.context, verb, arg, x, y) == 1, "one Session request accepted");
        game.run(1);
        expect(game.result.executed && !std::strcmp(RU_Failure(game.context), reason), verb);
    };
    send("camera", "-", 99, 99, "not-visible");
    send("fire-sw", "NukeSpecial", 99, 99, "not-visible");
    send("camera", "-", 60, 70, "");
    send("fire-sw", "NukeSpecial", 60, 70, "");
    send("fire-sw", "NukeSpecial", 60, 70, "not-ready");
    send("fire-sw", "Unknown", 60, 70, "not-owned");
    expect(game.count("qa failed result=not-ready") == 1 && game.count("qa action=fire-sw") == 4,
           "the failed launch is recorded once and leaves the Session open");
}

void sessionTracesFocusLikeAPlan() {
    Game game;
    game.context = RU_CreateSession(RU_ABI);
    game.snap.focus = RU_FOCUS_BACKGROUND;
    game.run(2); // no Action waits: the focus is traced all the same
    RU_Submit(game.context, "key", "F9", 120, 0);
    game.run(1);
    game.snap.focus = RU_FOCUS_FOREGROUND;
    game.run(1);
    const Lines expected{
        "100 qa play",
        "100 qa focus foreground=0",
        "102 qa action=key arg=F9 due=2 elapsed=2",
        "103 qa focus foreground=1",
    };
    expect(game.lines == expected, "a Session runs in the background and traces the focus on the frames a Plan would");
}

void sessionContextRefusals() {
    expect(!RU_CreateSession(RU_ABI + 1), "another interface version is refused");
    Game game;
    game.context = RU_CreateSession(RU_ABI);
    expect(RU_Submit(game.context, "dump", "abcdefghijklmnopqrstuvwxy", 0, 0) == RU_PLAN_ARG &&
               RU_Submit(game.context, "abcdefghijklmnop", "-", 0, 0) == RU_PLAN_ARG,
           "the Plan limits on verb and argument hold");
    expect(RU_Submit(game.context, "", "-", 0, 0) == RU_PLAN_MALFORMED &&
               RU_Submit(game.context, "dump", "a b", 0, 0) == RU_PLAN_MALFORMED &&
               RU_Submit(game.context, "dump", nullptr, 0, 0) == RU_PLAN_MALFORMED,
           "verb and argument are single tokens");
    expect(RU_Submit(nullptr, "end", "-", 0, 0) == 0 && RU_Withdraw(nullptr) == 0 && !RU_Failure(nullptr)[0],
           "a null context is refused");
    Game plan;
    plan.context = RU_Create("0 end - 0 0\n", RU_ABI);
    expect(RU_Submit(plan.context, "move", "-", 1, 40) == 0, "a Plan takes no further Action");
}

// ---- The channel, from inside one process ----
std::string slurp(const fs::path& file) {
    std::ifstream in(file, std::ios::binary);
    std::ostringstream out;
    out << in.rdbuf();
    return out.str();
}
fs::path freshRun(const fs::path& work, const char* name, bool session) {
    const fs::path dir = work / name;
    fs::remove_all(dir);
    fs::create_directories(dir);
    if (session) std::ofstream(dir / "session.flag", std::ios::binary) << "";
    std::ofstream(dir / "play.flag", std::ios::binary) << "";
    SetEnvironmentVariableW(RU_BuildMarker(), dir.c_str());
    return dir;
}

void sessionOpensOnlyWhenTheRunDirectoryAsks(const fs::path& work) {
    Game game;
    fs::path dir = freshRun(work, "no-flag", false);
    expect(!RU_SessionOpen(&game.host, 4242, 77001, RU_ABI) && !fs::exists(dir / "game.ready") && game.lines.empty(),
           "without session.flag no Session opens and nothing is written");
    dir = freshRun(work, "version", true);
    expect(!RU_SessionOpen(&game.host, 4242, 77001, RU_ABI + 1) && !fs::exists(dir / "game.ready"),
           "another interface version does not open");
    SetEnvironmentVariableW(RU_BuildMarker(), nullptr);
    expect(!RU_SessionOpen(&game.host, 4242, 77001, RU_ABI), "without the run directory variable nothing opens");
    expect(RU_SessionStep(nullptr, &game.snap, nullptr, &game.host, &game.result) == -1 &&
               RU_SessionDescribe(nullptr, &game.snap, &game.host) == 0,
           "a null Session is refused");

    dir = freshRun(work, "short-result", true);
    const unsigned long pid = GetCurrentProcessId();
    RU_Session* session = RU_SessionOpen(&game.host, 4242, pid, RU_ABI);
    expect(session != nullptr, "short-result Session opens");
    const int minBytes = RU_SIZE_THROUGH(RU_Result, closeWindow);
    alignas(RU_Result) int raw[sizeof(RU_Result) / sizeof(int) + 4];
    std::fill(std::begin(raw), std::end(raw), 0x5A5A5A5A);
    auto* shortRes = reinterpret_cast<RU_Result*>(raw);
    shortRes->size = minBytes - 4;
    game.sync();
    expect(RU_SessionStep(session, &game.snap, nullptr, &game.host, shortRes) == -1,
           "RU_SessionStep refuses RU_Result shorter than closeWindow");
    shortRes->size = minBytes;
    expect(RU_SessionStep(session, &game.snap, nullptr, &game.host, shortRes) == 0 &&
               shortRes->size == minBytes && shortRes->active == 1 &&
               raw[minBytes / int(sizeof(int))] == 0x5A5A5A5A,
           "RU_SessionStep accepts minimal RU_Result without writing past closeWindow");
    RU_SessionClose(session);
}

void sessionAnswersOneRequestWithOneReply(const fs::path& work) {
    const fs::path dir = freshRun(work, "exchange", true);
    Game game;
    const unsigned long pid = GetCurrentProcessId();
    RU_Session* session = RU_SessionOpen(&game.host, 4242, pid, RU_ABI);
    expect(session != nullptr, "a run directory with session.flag opens a Session");
    expect(slurp(dir / "game.ready") == "4242 " + std::to_string(pid) + "\r\n", "game.ready names the window and the process");
    expect(game.lines == Lines{"100 qa session ready pid=" + std::to_string(pid)}, "opening is traced");
    expect(!RU_SessionOpen(&game.host, 4242, pid, RU_ABI), "one channel per game process");

    auto paint = [&] {
        game.sync();
        expect(RU_SessionStep(session, &game.snap, nullptr, &game.host, &game.result) == 0, "the Session steps");
        ++game.snap.frame;
    };
    paint();
    const std::wstring name = L"\\\\.\\pipe\\ra2use-session-" + std::to_wstring(pid);
    HANDLE agent = CreateFileW(name.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, 0, nullptr);
    expect(agent != INVALID_HANDLE_VALUE, "an agent connects to the channel");
    expect(CreateFileW(name.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, 0, nullptr) ==
               INVALID_HANDLE_VALUE,
           "a second agent cannot connect at the same time");
    DWORD done = 0;
    const char ask[] = "1 action key F9 120 0\n";
    expect(WriteFile(agent, ask, sizeof ask - 1, &done, nullptr) && done == sizeof ask - 1, "the agent sends a request");
    paint(); // frame 101: read and run
    expect(game.result.key == 120, "the Action reaches the host through the executor");
    char buffer[1024]{};
    DWORD available = 0;
    expect(PeekNamedPipe(agent, nullptr, 0, nullptr, &available, nullptr) && available > 0 &&
               ReadFile(agent, buffer, sizeof buffer - 1, &done, nullptr),
           "the reply is there after the paint on which the Action ran");
    const std::string expected =
        "{\"id\":1,\"protocol\":1,\"request\":\"action\",\"status\":\"ok\",\"reason\":\"\",\"frame\":101,"
        "\"session\":\"playing\",\"result\":\"\",\"singlePlayer\":1,\"inputAllowed\":1,\"panelDisabled\":0,"
        "\"verb\":\"key\",\"arg\":\"F9\",\"x\":120,\"y\":0,\"ran\":1,\"at\":1,\"index\":0,"
        "\"trace\":[\"qa action=key arg=F9 due=1 elapsed=1\"]}\n";
    expect(std::string(buffer, done) == expected, "one reply: the frame it ran on, the result and the Trace");
    paint();
    expect(PeekNamedPipe(agent, nullptr, 0, nullptr, &available, nullptr) && available == 0, "and no second reply");
    CloseHandle(agent);
    paint();
    RU_SessionClose(session);
    expect(slurp(dir / "session.jsonl") ==
               "{\"index\":0,\"at\":1,\"frame\":101,\"verb\":\"key\",\"arg\":\"F9\",\"x\":120,\"y\":0,"
               "\"status\":\"ok\",\"reason\":\"\"}\n",
           "the Action that ran is recorded in the Evidence directory");
    const std::string summary = slurp(dir / "session.json");
    expect(summary.find("\"result\": \"open\"") != std::string::npos &&
               summary.find("\"actions\": 1") != std::string::npos &&
               summary.find("\"connections\": 1") != std::string::npos,
           "a Session closed without an end still leaves its summary");
    expect(CreateFileW(name.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, 0, nullptr) ==
               INVALID_HANDLE_VALUE && GetLastError() == ERROR_FILE_NOT_FOUND,
           "closing the Session removes the channel");
}

void sessionChecksGatesAndReadOnlyGrid(const fs::path& work) {
    const fs::path dir = freshRun(work, "gates", true);
    Game game;
    const unsigned long pid = GetCurrentProcessId();
    RU_Session* session = RU_SessionOpen(&game.host, 4242, pid, RU_ABI);
    expect(session != nullptr, "gates Session opens");
    RU_SessionState state{sizeof state, 0};

    auto paint = [&] {
        game.sync();
        expect(RU_SessionStep(session, &game.snap, &state, &game.host, &game.result) == 0, "gates Session steps");
        ++game.snap.frame;
    };
    paint();
    const std::wstring name = L"\\\\.\\pipe\\ra2use-session-" + std::to_wstring(pid);
    HANDLE agent = CreateFileW(name.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr, OPEN_EXISTING, 0, nullptr);
    expect(agent != INVALID_HANDLE_VALUE, "agent connects for gate checks");

    auto askAndRead = [&](const char* req) {
        DWORD done = 0;
        expect(WriteFile(agent, req, DWORD(std::strlen(req)), &done, nullptr), "write request");
        paint();
        char buffer[4096]{};
        DWORD available = 0;
        expect(PeekNamedPipe(agent, nullptr, 0, nullptr, &available, nullptr) && available > 0 &&
                   ReadFile(agent, buffer, sizeof buffer - 1, &done, nullptr),
               "read reply");
        return std::string(buffer, done);
    };

    game.build = {RU_Build{"GAPOWR", RU_BUILD_READY}};
    auto grid = askAndRead("10 grid 99 99 1 GAPOWR\n");
    expect(grid.find(R"("grid":{"x":99,"y":99,"radius":1,"type":"GAPOWR","cells":[)") != std::string::npos &&
               grid.find(R"({"x":99,"y":99,"shrouded":true})") != std::string::npos &&
               grid.find("SECRET") == std::string::npos &&
               grid.find(R"({"x":100,"y":100,"shrouded":false,"height":3,"land":"Clear","passable":true,)"
                         R"("ore":0,"placeable":true})") != std::string::npos &&
               !fs::exists(dir / "session.jsonl"),
           "grid masks every detail at the hidden center and does not run or record an Action");
    for (const char* bad : {"11 grid 0 -1 1\n", "12 grid 512 0 1\n", "13 grid 0 0 0\n",
                            "14 grid 0 0 13\n", "15 grid 0 0 1 X=Y\n", "16 grid 0 0 1 GAPOWR extra\n"}) {
        expect(askAndRead(bad).find(R"("reason":"malformed")") != std::string::npos,
               "the game checks grid requests independently of the client");
    }
    game.host.size = RU_SIZE_THROUGH(RU_Host, input);
    expect(askAndRead("17 grid 60 70 4\n").find(R"("reason":"unsupported")") != std::string::npos,
           "older hosts have no grid callback even when bytes after their struct are nonzero");
    game.host.size = sizeof game.host;
    game.snap.targetId = 999;
    game.snap.targetX = 75;
    game.snap.targetY = 80;
    expect(askAndRead("18 state\n").find(R"("targetId":0,"targetX":0,"targetY":0)") != std::string::npos,
           "a hidden panel target is masked even when the host retained a stale lock");
    game.visible = {{999, 60, 120, "E2", 75, 80, RU_SIDE_ALLY}};
    expect(askAndRead("19 state\n").find(R"("targetId":999,"targetX":75,"targetY":80)") != std::string::npos,
           "the panel shows a visible lock on the next frame");

    // 1. Action arriving while panelDisabled && !inputAllowed is refused immediately without withdrawal.
    state.panelDisabled = 1;
    game.snap.inputAllowed = 0;
    std::string reply = askAndRead("1 action key F9 120 0\n");
    expect(reply.find("\"status\":\"refused\"") != std::string::npos &&
               reply.find("\"reason\":\"panel-disabled\"") != std::string::npos,
           "panel-disabled refuses action");
    expect(game.count("qa session withdrawn") == 0, "panel-disabled on arrival never emits qa session withdrawn");

    // 2. wait arriving while !singlePlayer is refused with not-single-player.
    state.panelDisabled = 0;
    game.snap.inputAllowed = 1;
    game.snap.singlePlayer = 0;
    reply = askAndRead("2 wait 200\n");
    expect(reply.find("\"request\":\"wait\"") != std::string::npos &&
               reply.find("\"status\":\"refused\"") != std::string::npos &&
               reply.find("\"reason\":\"not-single-player\"") != std::string::npos,
           "wait outside single-player is refused");

    // 3. singlePlayer dropping while wait is already in flight refuses with not-single-player.
    game.snap.singlePlayer = 1;
    DWORD done = 0;
    const char waitReq[] = "3 wait 500\n";
    expect(WriteFile(agent, waitReq, sizeof waitReq - 1, &done, nullptr), "send in-flight wait");
    paint(); // accepted as in-flight Wait
    DWORD available = 0;
    expect(PeekNamedPipe(agent, nullptr, 0, nullptr, &available, nullptr) && available == 0, "wait is pending");
    game.snap.singlePlayer = 0;
    paint(); // singlePlayer dropped while waiting
    char buffer[1024]{};
    expect(PeekNamedPipe(agent, nullptr, 0, nullptr, &available, nullptr) && available > 0 &&
               ReadFile(agent, buffer, sizeof buffer - 1, &done, nullptr),
           "dropped single-player answers pending wait");
    reply.assign(buffer, done);
    expect(reply.find("\"id\":3") != std::string::npos &&
               reply.find("\"status\":\"refused\"") != std::string::npos &&
               reply.find("\"reason\":\"not-single-player\"") != std::string::npos,
           "pending wait is refused when singlePlayer drops");

    CloseHandle(agent);
    RU_SessionClose(session);
    const std::string summary = slurp(dir / "session.json");
    expect(summary.find("\"withdrawn\": 0") != std::string::npos &&
               summary.find("\"refused\": 10") != std::string::npos,
           "summary records 10 refusals and 0 withdrawals");
}

#include "session_game.inl"
}

int main(int argc, char** argv) {
    if (argc >= 3 && !std::strcmp(argv[1], "--game")) return fakeGame(argc, argv);
    const fs::path work = fs::absolute(argc > 1 ? argv[1] : "session-work");

    sessionRunsEachActionOnTheNextLogicFrame();
    sessionActionWaitsWhileInputIsNotAllowed();
    failedSessionActionIsReportedAndNotRetried();
    sessionRecallsTheSurvivingGroupMembers();
    sessionRefusesHiddenTargetsAndChargingWeapons();
    sessionTracesFocusLikeAPlan();
    sessionContextRefusals();
    sessionOpensOnlyWhenTheRunDirectoryAsks(work);
    sessionAnswersOneRequestWithOneReply(work);
    sessionChecksGatesAndReadOnlyGrid(work);

    std::printf("%d session checks passed\n", passed);
    return 0;
}
