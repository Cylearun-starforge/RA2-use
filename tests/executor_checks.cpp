// Checks of the Action executor through its host interface, with a fake host.
// No game, no engine headers. Expected Trace lines are literals in the formats
// the offline Verification parses.
//
//   executor_checks.exe [work-dir]         run the checks (work-dir holds scratch run directories)
//   executor_checks.exe --replay plan.txt  print the Trace of that Plan as an events.log
#define _CRT_SECURE_NO_WARNINGS // sscanf on reference lines
#include "../executor/ra2use_executor.h"
#include "../executor/ra2use_session.h"
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <fcntl.h>
#include <io.h>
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

// The fake host: records Trace lines with the frame they were written on, and
// answers the callbacks from plain fields.
struct Game {
    Lines lines; // "<frame> <text>"
    struct Input {
        int frame, event, key, x, y;
        bool operator==(const Input&) const = default;
    };
    std::vector<Input> input;
    std::vector<RU_Unit> owned, selected;
    std::vector<RU_Text> texts;
    std::vector<int> selections;
    int selectAnswer = 1, projectAnswer = 1, exitAnswer = 1, exits = 0;
    RU_Projection projection{};
    int projectedX = -1, projectedY = -1;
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
        game->selections.push_back(id);
        return game->selectAnswer;
    }
    static int __cdecl project(void* user, int x, int y, RU_Projection* out) {
        auto game = static_cast<Game*>(user);
        game->projectedX = x;
        game->projectedY = y;
        *out = game->projection;
        return game->projectAnswer;
    }
    static int __cdecl queueExit(void* user) {
        auto game = static_cast<Game*>(user);
        ++game->exits;
        return game->exitAnswer;
    }

    explicit Game(const char* plan, int version = RU_ABI) {
        snap.size = sizeof snap;
        snap.frame = 100;
        snap.singlePlayer = snap.inputAllowed = 1;
        snap.viewWidth = 1280;
        snap.viewHeight = 720;
        signals.size = sizeof signals;
        signals.play = 1;
        host = RU_Host{sizeof host, this, trace, select, project, queueExit};
        host.input = [](void* user, int event, int key, int x, int y) {
            auto& game = *static_cast<Game*>(user);
            game.input.push_back({game.snap.frame, event, key, x, y});
        };
        result.size = sizeof result;
        if (plan) context = RU_Create(plan, version);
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
    }
    // One paint on the current logic frame.
    int paint() {
        sync();
        return RU_Step(context, &snap, &signals, &host, &result);
    }
    // One paint on each of the next `frames` logic frames.
    void run(int frames) {
        for (int i = 0; i < frames; ++i) {
            paint();
            if (result.describe) RU_Describe(context, &snap, &host);
            ++snap.frame;
        }
    }
    int count(const char* part) const {
        int n = 0;
        for (const auto& l : lines) n += l.find(part) != std::string::npos;
        return n;
    }
    bool finished(const char* reason) const {
        return result.state == RU_STATE_FINISHED && !std::strcmp(result.reason, reason);
    }
};
RU_Unit unit(int id, const char* type, int x, int y, int health = 100, int strength = 100) {
    RU_Unit u{id, health, strength, {}, x, y};
    strncpy_s(u.type, type, _TRUNCATE);
    return u;
}

void planReplaysEachActionOnItsFrame() {
    Game game("0 key F9 120 0\r\n3 click - 123 534\r\n5 end - 0 0\r\n");
    expect(game.context && RU_ActionCount(game.context) == 3, "a three-Action Plan is accepted");
    game.run(8);
    const Lines expected{
        "100 qa play",
        "100 qa action=key arg=F9 due=0 elapsed=0",
        "103 qa action=click arg=- due=3 elapsed=3",
        "105 qa action=end arg=- due=5 elapsed=5",
        "105 qa finished result=complete",
    };
    expect(game.lines == expected, "a Plan leaves one Trace line per Action on its frame, then the result");
    expect(game.finished("complete"), "the result reports complete");
}

void resultReportsPlanFrameAndExecutedFrame() {
    Game game("0 move - 10 40\n4 end - 0 0\n");
    game.paint();
    expect(game.result.executed == 1 && game.result.index == 0 && game.result.due == 0 &&
               game.result.elapsed == 0 && game.result.frame == 100 && game.result.state == RU_STATE_PLAYING,
           "the result names the Action, its Plan frame and the frame it ran on");
    game.snap.frame = 101;
    game.paint();
    expect(game.result.executed == 0 && game.result.index == -1 && game.result.due == -1,
           "a step without an Action reports none");
}

void keyIsDownForOneLogicFrame() {
    Game game("0 key F9 120 0\n1 key F10 121 0\n9 end - 0 0\n");
    game.paint();
    expect(game.result.active == 1 && game.result.key == 120, "the key of the Action is down on its frame");
    game.paint();
    expect(game.result.key == 120 && game.count("qa action=") == 1,
           "a second paint on the same logic frame runs no further Action and keeps the key");
    game.snap.frame = 101;
    game.paint();
    expect(game.result.key == 121, "the next Action runs on the next frame");
    game.snap.frame = 102;
    game.paint();
    expect(game.result.key == 0, "the key is released on the following frame");
    const std::vector<Game::Input> keys{
        {100, RU_INPUT_DOWN, VK_F9, 200, 200}, {101, RU_INPUT_UP, VK_F9, 200, 200},
        {101, RU_INPUT_DOWN, VK_F10, 200, 200}, {102, RU_INPUT_UP, VK_F10, 200, 200},
    };
    expect(game.input == keys, "each hotkey reaches the game once and is released before the next Action");
}

void modifierChord() {
    Game game("0 key CTRL+SHIFT+F9 888 0\n1 end - 0 0\n");
    game.paint();
    game.paint();
    expect(game.result.key == VK_F9, "a chord keeps the base virtual key in the ABI 1 result");
    ++game.snap.frame;
    game.snap.inputAllowed = 0;
    game.paint();
    const std::vector<Game::Input> keys{
        {100, RU_INPUT_DOWN, VK_CONTROL, 200, 200}, {100, RU_INPUT_DOWN, VK_SHIFT, 200, 200},
        {100, RU_INPUT_DOWN, VK_F9, 200, 200}, {101, RU_INPUT_UP, VK_F9, 200, 200},
        {101, RU_INPUT_UP, VK_SHIFT, 200, 200}, {101, RU_INPUT_UP, VK_CONTROL, 200, 200},
    };
    expect(game.input == keys && !game.result.key, "a chord is released after one frame even during input lock");
}

void actionWaitsWhileInputIsNotAllowed() {
    Game game("0 key F9 120 0\n2 key F9 120 0\n3 end - 0 0\n");
    game.snap.inputAllowed = 0;
    game.run(3);
    expect(game.lines.empty() && game.result.state == RU_STATE_WAITING,
           "the Plan does not start while input is not allowed");
    game.snap.inputAllowed = 1;
    game.run(2); // frames 103, 104: elapsed 0 and 1
    game.snap.inputAllowed = 0;
    game.run(3); // frames 105..107: the Action due at 2 waits
    expect(game.count("qa action=") == 1, "a due Action is not consumed while input is not allowed");
    game.snap.inputAllowed = 1;
    game.run(2);
    const Lines expected{
        "103 qa play",
        "103 qa action=key arg=F9 due=0 elapsed=0",
        "108 qa action=key arg=F9 due=2 elapsed=5",
        "109 qa action=end arg=- due=3 elapsed=6",
        "109 qa finished result=complete",
    };
    expect(game.lines == expected, "a delayed Action runs on the first allowed frame, one Action per frame");
}

void planStartsOnThePlaySignal() {
    Game game("0 end - 0 0\n");
    game.signals.play = 0;
    game.run(4);
    expect(game.lines.empty() && game.result.active == 1 && game.result.state == RU_STATE_WAITING,
           "nothing runs before the play signal, but the executor already owns the input");
    game.signals.play = 1;
    game.run(1);
    expect(game.lines == Lines{"104 qa play", "104 qa action=end arg=- due=0 elapsed=0",
                               "104 qa finished result=complete"},
           "frame 0 of the Plan is the first frame after the play signal");
}

void nothingRunsOutsideSinglePlayer() {
    Game game("0 end - 0 0\n");
    game.snap.singlePlayer = 0;
    game.run(3);
    game.signals.stop = 1;
    game.run(1);
    expect(game.lines.empty() && game.exits == 0 && game.result.state == RU_STATE_WAITING,
           "outside a single-player game no Action runs and no exit is queued");
}

void selectTakesTheFirstOwnUnitOfThatType() {
    Game game("0 select amcv 0 0\n1 end - 0 0\n");
    game.owned = {unit(7, "E1", 1, 1), unit(11, "AMCV", 40, 50), unit(12, "AMCV", 41, 50)};
    game.run(2);
    expect(game.selections == std::vector<int>{11}, "select asks the host for the first own unit of that type");
    expect(game.finished("complete") && game.lines[1] == "100 qa action=select arg=amcv due=0 elapsed=0",
           "the Trace keeps the argument as written in the Plan");
}
void selectFails(const char* reason, int answer, bool present, size_t calls) {
    Game game("0 select AMCV 0 0\n1 key F9 120 0\n2 end - 0 0\n");
    if (present) game.owned = {unit(11, "AMCV", 40, 50)};
    game.selectAnswer = answer;
    game.run(4);
    const Lines expected{"100 qa play", "100 qa action=select arg=AMCV due=0 elapsed=0",
                         std::string("100 qa finished result=") + reason};
    expect(game.lines == expected && game.finished(reason), reason);
    expect(game.selections.size() == calls && game.result.key == 0, "a failed Action stops the Plan without a retry");
}

void pointerActions() {
    Game game("0 move - 300 400\n1 click - 123 534\n2 end - 0 0\n");
    game.paint();
    expect(game.result.pointerX == 300 && game.result.pointerY == 400 && game.result.release == 0,
           "move places the pointer without a release");
    game.snap.frame = 101;
    game.paint();
    expect(game.result.pointerX == 123 && game.result.pointerY == 534 && game.result.release == 1,
           "click places the pointer and asks for a left release");
    game.paint();
    expect(game.result.release == 0, "the release is asked for once");
    const std::vector<Game::Input> events{
        {100, RU_INPUT_MOVE, 0, 300, 400}, {101, RU_INPUT_MOVE, 0, 123, 534},
        {101, RU_INPUT_DOWN, VK_LBUTTON, 123, 534}, {101, RU_INPUT_UP, VK_LBUTTON, 123, 534},
    };
    expect(game.input == events, "the game receives one move and one full click, even with a repeated paint");
}
void rightClickUsesLastAcceptedPoint() {
    Game game(nullptr);
    game.context = RU_CreateSession(RU_ABI);
    game.owned = {unit(11, "AMCV", 40, 50)};
    game.projection = RU_Projection{640, 360, 41, 48};
    RU_Submit(game.context, "hover", "AMCV", 1, -2);
    game.run(1);
    RU_Submit(game.context, "click", "-", -7, 100);
    game.run(1);
    RU_Submit(game.context, "map", "AMCV", 0, 0);
    game.projection = RU_Projection{300, 400, 41, 48}; // wrong cell
    game.run(1);
    RU_Submit(game.context, "key", "RIGHT", 2, 0);
    game.paint();
    game.paint();
    ++game.snap.frame;
    game.paint();
    const std::vector<Game::Input> events{
        {100, RU_INPUT_MOVE, 0, 640, 360},
        {103, RU_INPUT_DOWN, VK_RBUTTON, 640, 360}, {104, RU_INPUT_UP, VK_RBUTTON, 640, 360},
    };
    expect(game.input == events, "failed Session clicks never move the target of the next right button press");
}
void pointerOutsideTheView(const char* plan) {
    Game game(plan);
    game.run(3);
    expect(game.finished("outside-view") && game.count("qa action=") == 1 && game.result.release == 0, plan);
}

void mapProjectsACellNextToAUnit() {
    Game game("0 map AMCV 1 -2\n1 hover AMCV 0 0\n2 end - 0 0\n");
    game.owned = {unit(11, "AMCV", 40, 50)};
    game.projection = RU_Projection{640, 360, 41, 48};
    game.paint();
    expect(game.projectedX == 41 && game.projectedY == 48, "map projects the unit's cell plus the offset");
    expect(game.result.pointerX == 640 && game.result.pointerY == 360 && game.result.release == 1,
           "map places the pointer on the cell and asks for a left release");
    expect(game.lines.back() == "100 qa projection expected=41,48 actual=41,48 mouse=640,360",
           "the projection is traced");
    game.snap.frame = 101;
    game.projection = RU_Projection{600, 380, 40, 50};
    game.paint();
    expect(game.result.pointerX == 600 && game.result.release == 0 && game.result.state == RU_STATE_PLAYING,
           "hover places the pointer without a release");
}
void projectionFails(const char* what, int answer, RU_Projection projection, const char* reason, int traced,
                     bool present = true) {
    Game game("0 map AMCV 1 0\n1 end - 0 0\n");
    if (present) game.owned = {unit(11, "AMCV", 40, 50)};
    game.projectAnswer = answer;
    game.projection = projection;
    game.run(3);
    expect(game.finished(reason) && game.result.release == 0 && game.count("qa projection") == traced &&
               game.count("qa action=") == 1,
           what);
}

void badActions() {
    for (const char* plan : {
             "0 key F0 0 0\n1 end - 0 0\n",
             "0 key X 256 0\n1 end - 0 0\n",
             "0 key - 120 0\n1 end - 0 0\n",
             "0 key F9 120 1\n1 end - 0 0\n",
             "0 key F9 121 0\n1 end - 0 0\n",
             "0 key F9 888 0\n1 end - 0 0\n",
             "0 key SHIFT+CTRL+F9 888 0\n1 end - 0 0\n",
             "0 key ALT+ALT 1042 0\n1 end - 0 0\n",
             "0 key CTRL+F09 632 0\n1 end - 0 0\n",
             "0 key RIGHT 1 0\n1 end - 0 0\n",
             "0 attack E1 0 0\n1 end - 0 0\n",
             "0 dump - 0 0\n1 end - 0 0\n",
             "0 dump a.b 0 0\n1 end - 0 0\n",
             "0 dump shot 1 0\n1 end - 0 0\n",
             "0 dump shot 0 1\n1 end - 0 0\n",
             "0 select - 0 0\n1 end - 0 0\n",
             "0 select AMCV 1 0\n1 end - 0 0\n",
             "0 select AM/CV 0 0\n1 end - 0 0\n",
             "0 move AMCV 300 400\n1 end - 0 0\n",
             "0 click AMCV 123 534\n1 end - 0 0\n",
             "0 hover - 0 0\n1 end - 0 0\n",
             "0 map AM/CV 1 0\n1 end - 0 0\n",
             "0 end extra 0 0\n",
             "0 end - 1 0\n",
         }) {
        Game game(plan);
        game.owned = {unit(11, "AMCV", 40, 50)};
        game.paint();
        expect(game.finished("bad-action") && game.result.key == 0 && game.result.describe == 0 &&
                   game.result.release == 0 && game.input.empty() && game.count("qa action=") == 1,
               plan);
    }
}
void missingCallbackIsUnsupported() {
    Game game("0 select AMCV 0 0\n1 end - 0 0\n");
    game.owned = {unit(11, "AMCV", 40, 50)};
    game.host.select = nullptr;
    game.run(2);
    expect(game.finished("unsupported"), "an Action the host cannot perform fails as unsupported");
}

void dumpDescribesTheStateAfterTheHostStep() {
    Game game("0 click - 123 534\n1 dump too_close 0 0\n2 end - 0 0\n");
    game.run(1);
    game.paint();
    expect(game.result.describe == 1 && !std::strcmp(game.result.label, "too_close"),
           "dump asks the host to describe after its own step");
    // The host's own step ran in between: the snapshot now holds its outcome.
    game.snap.money = 9925;
    game.snap.aiming = 1;
    game.snap.draws = 12;
    game.snap.targetId = 0;
    game.snap.targetX = 41;
    game.snap.targetY = 50;
    game.owned = game.selected = {unit(11, "AMCV", 40, 50, 900, 1000)};
    game.texts = {{20, 500, "应急维修"}, {0, 0, ""}, {20, 520, "冷却中 3"}, {0, 0, nullptr}};
    game.sync();
    expect(RU_Describe(game.context, &game.snap, &game.host) == 1, "the dump is written");
    expect(RU_Describe(game.context, &game.snap, &game.host) == 0, "the dump is written once");
    const Lines expected{
        "100 qa play",
        "100 qa action=click arg=- due=0 elapsed=0",
        "101 qa action=dump arg=too_close due=1 elapsed=1",
        "101 qa dump=too_close money=9925 selected=1 aiming=1 draws=12 cursor=123,534 target=0 cell=41,50",
        "101 qa unit=AMCV id=11 cell=40,50 hp=900 max=1000",
        "101 qa textpos=20,500 text=应急维修",
        "101 qa textpos=20,520 text=冷却中 3",
    };
    expect(game.lines == expected, "dump lines keep the format Verification and scenario checks match");
}

void stopCancelsAndLeavesTheGame() {
    Game game("0 key F9 120 0\n50 end - 0 0\n");
    game.run(2);
    game.signals.stop = 1;
    game.signals.ms = 1000;
    game.paint();
    expect(game.finished("cancel") && game.exits == 1 && game.result.closeWindow == 0,
           "stop cancels a running Plan and queues the engine exit");
    game.signals.ms = 5999;
    game.paint();
    expect(game.exits == 1 && game.result.closeWindow == 0 && game.result.active == 1,
           "the exit is queued once and given five seconds");
    game.signals.ms = 6000;
    game.paint();
    expect(game.result.closeWindow == 1 && game.result.active == 0,
           "after five seconds the host is told to close the window and takes the input back");
    game.signals.ms = 12000;
    game.paint();
    expect(game.result.closeWindow == 0, "the window close is asked for once");
    const Lines expected{"100 qa play", "100 qa action=key arg=F9 due=0 elapsed=0", "102 qa finished result=cancel",
                         "102 qa exit queued=1", "102 qa exit fallback=window-close"};
    expect(game.lines == expected, "cancel, exit and fallback are traced");
}
void completedPlanLeavesExactlyTwoEndMarkers() {
    Game game("0 end - 0 0\n");
    game.run(5);
    game.signals.stop = 1;
    game.run(3);
    expect(game.count("qa finished ") == 1 && game.count("qa exit ") == 1 &&
               game.lines.back() == "105 qa exit queued=1" && game.finished("complete"),
           "a completed Plan leaves one finished line and one exit line");
    Game refused("0 end - 0 0\n");
    refused.exitAnswer = 0;
    refused.signals.stop = 1;
    refused.run(1);
    expect(refused.lines == Lines{"100 qa finished result=cancel", "100 qa exit queued=0"},
           "a refused exit is traced as not queued");
}

// Compared against a narrow literal on purpose: this file must not put the UTF-16
// marker into the binary itself, or the build script's marker check would prove nothing.
bool markerIs(const char* name) {
    const wchar_t* marker = RU_BuildMarker();
    size_t i = 0;
    for (; name[i]; ++i)
        if (marker[i] != wchar_t(name[i])) return false;
    return !marker[i];
}

void planLimits() {
    RU_Action actions[4];
    expect(RU_ParsePlan("0 select AMCV 0 0\r\n18 key F9 120 0\r\n49 click - 123 534\r\n151 end - 0 0\r\n", actions, 4) == 4,
           "a Plan in the existing format parses");
    expect(actions[0].kind == RU_KIND_SELECT && !std::strcmp(actions[0].arg, "AMCV") && actions[1].at == 18 &&
               actions[1].kind == RU_KIND_KEY && actions[1].x == 120 && actions[2].kind == RU_KIND_CLICK &&
               actions[2].x == 123 && actions[2].y == 534 && !std::strcmp(actions[2].arg, "-") &&
               actions[3].kind == RU_KIND_END && !std::strcmp(actions[3].verb, "end"),
           "each Action carries its frame, kind, argument and numbers");
    expect(RU_ParsePlan("0 hover AMCV -1 -2\n1 end - 0 0", nullptr, 0) == 2, "offsets may be negative; checking syntax needs no buffer");
    expect(RU_ParsePlan("", nullptr, 0) == RU_PLAN_EMPTY && RU_ParsePlan(" \r\n", nullptr, 0) == RU_PLAN_EMPTY &&
               RU_ParsePlan(nullptr, nullptr, 0) == RU_PLAN_EMPTY,
           "an empty Plan is refused");
    expect(RU_ParsePlan("0 end - 0\n", nullptr, 0) == RU_PLAN_MALFORMED &&
               RU_ParsePlan("x end - 0 0\n", nullptr, 0) == RU_PLAN_MALFORMED &&
               RU_ParsePlan("0 click - 1.5 40\n1 end - 0 0\n", nullptr, 0) == RU_PLAN_MALFORMED &&
               RU_ParsePlan("0 click - 99999999999 40\n1 end - 0 0\n", nullptr, 0) == RU_PLAN_MALFORMED,
           "a line that is not five tokens with int numbers is refused");
    expect(RU_ParsePlan("-1 end - 0 0\n", nullptr, 0) == RU_PLAN_FRAME &&
               RU_ParsePlan("18001 end - 0 0\n", nullptr, 0) == RU_PLAN_FRAME &&
               RU_ParsePlan("18000 end - 0 0\n", nullptr, 0) == 1,
           "frames run from 0 to 18000");
    expect(RU_ParsePlan("5 key F9 120 0\n5 end - 0 0\n", nullptr, 0) == RU_PLAN_ORDER &&
               RU_ParsePlan("5 key F9 120 0\n4 end - 0 0\n", nullptr, 0) == RU_PLAN_ORDER,
           "frames must increase strictly");
    expect(RU_ParsePlan("0 dump abcdefghijklmnopqrstuvwx 0 0\n1 end - 0 0\n", nullptr, 0) == 2 &&
               RU_ParsePlan("0 dump abcdefghijklmnopqrstuvwxy 0 0\n1 end - 0 0\n", nullptr, 0) == RU_PLAN_ARG,
           "an argument has at most 24 characters");
    expect(RU_ParsePlan("0 key F9 120 0\n", nullptr, 0) == RU_PLAN_NO_END, "the last Action must be end");
    expect(RU_ParsePlan("0 key F9 120 0\n1 end - 0 0\n", actions, 1) == RU_PLAN_TOO_MANY, "a short buffer is reported");
    std::string plan;
    for (int i = 0; i < 511; ++i) plan += std::to_string(i) + " key F9 120 0\n";
    expect(RU_ParsePlan((plan + "511 end - 0 0\n").c_str(), nullptr, 0) == 512, "512 Actions are accepted");
    expect(RU_ParsePlan((plan + "511 key F9 120 0\n512 end - 0 0\n").c_str(), nullptr, 0) == RU_PLAN_TOO_MANY,
           "513 Actions are refused");
}

void interfaceRefusesWhatItCannotRead() {
    expect(!Game("0 end - 0 0\n", RU_ABI + 1).context, "another interface version is refused");
    expect(!Game("0 key F9 120 0\n").context, "an invalid Plan gives no context");
    Game game("0 end - 0 0\n");
    game.snap.size = 8;
    expect(game.paint() == -1, "a snapshot of the wrong size is refused");
    game.snap.size = sizeof game.snap;
    game.host.trace = nullptr;
    expect(game.paint() == -1 && game.result.state == RU_STATE_WAITING, "a host without a Trace callback is refused");
    expect(RU_Step(nullptr, &game.snap, &game.signals, &game.host, &game.result) == -1 &&
               RU_Describe(nullptr, &game.snap, &game.host) == 0 && RU_ActionCount(nullptr) == 0,
           "a null context is refused");
    expect(markerIs("COMMANDLINK_QA_RUN"), "the QA build marker is the run directory variable");

    // Version-clamped RU_Result: an older or minimal host buffer of size
    // RU_SIZE_THROUGH(RU_Result, closeWindow) is accepted without writing past it.
    Game minimal("0 key F9 120 0\n1 end - 0 0\n");
    const int minBytes = RU_SIZE_THROUGH(RU_Result, closeWindow);
    alignas(RU_Result) int raw[sizeof(RU_Result) / sizeof(int) + 4];
    std::fill(std::begin(raw), std::end(raw), 0x5A5A5A5A);
    auto* shortRes = reinterpret_cast<RU_Result*>(raw);
    shortRes->size = minBytes - 4;
    minimal.sync();
    expect(RU_Step(minimal.context, &minimal.snap, &minimal.signals, &minimal.host, shortRes) == -1,
           "an RU_Result shorter than closeWindow is refused");
    shortRes->size = minBytes;
    expect(RU_Step(minimal.context, &minimal.snap, &minimal.signals, &minimal.host, shortRes) == 0,
           "an RU_Result covering through closeWindow is accepted");
    expect(shortRes->size == minBytes && shortRes->active == 1 && shortRes->key == 120,
           "covered RU_Result fields are populated");
    expect(raw[minBytes / int(sizeof(int))] == 0x5A5A5A5A,
           "bytes past the caller's covered RU_Result version are untouched");
}

// ---- Run directory ----
std::string slurp(const fs::path& file) {
    std::ifstream in(file, std::ios::binary);
    std::ostringstream out;
    out << in.rdbuf();
    return out.str();
}
void spit(const fs::path& file, const std::string& text) { std::ofstream(file, std::ios::binary) << text; }
fs::path freshRun(const fs::path& work, const char* name) {
    const fs::path dir = work / name;
    fs::remove_all(dir);
    fs::create_directories(dir);
    SetEnvironmentVariableW(RU_BuildMarker(), dir.c_str());
    return dir;
}

void runDirectoryHandshake(const fs::path& work) {
    const fs::path dir = freshRun(work, "handshake");
    spit(dir / "plan.txt", "0 dump first 0 0\r\n2 end - 0 0\r\n");
    Game game(nullptr);
    RU_Run* run = RU_RunOpen(&game.host, 4242, 77, RU_ABI);
    expect(run != nullptr, "a run directory with a Plan opens");
    expect(slurp(dir / "game.ready") == "4242 77\r\n", "game.ready names the window and the process");
    expect(game.lines == Lines{"100 qa ready pid=77 actions=2"}, "opening is traced");
    auto step = [&] {
        game.sync();
        expect(RU_RunStep(run, &game.snap, &game.host, &game.result) == 0, "the run steps");
        const int described = game.result.describe ? RU_RunDescribe(run, &game.snap, &game.host) : 0;
        ++game.snap.frame;
        return described;
    };
    step();
    expect(game.lines.size() == 1 && game.result.active == 1, "the Plan waits for play.flag");
    spit(dir / "play.flag", "");
    expect(step() == 1 && slurp(dir / "screenshot.request") == "first\r\n",
           "dump asks the recorder for a screenshot under its label");
    expect(!fs::exists(dir / "result.txt"), "no result while the Plan runs");
    fs::remove(dir / "play.flag");
    step();
    step();
    expect(game.finished("complete") && slurp(dir / "result.txt") == "complete\r\n",
           "result.txt holds the result; play.flag is needed only to start");
    spit(dir / "stop.flag", "");
    step();
    expect(game.exits == 1 && game.lines.back() == "104 qa exit queued=1", "stop.flag queues the exit");
    expect(slurp(dir / "result.txt") == "complete\r\n", "the result is written once");
    RU_RunClose(run);
}
void runDirectoryCancel(const fs::path& work) {
    const fs::path dir = freshRun(work, "cancel");
    spit(dir / "plan.txt", "0 key F9 120 0\n900 end - 0 0\n");
    Game game(nullptr);
    RU_Run* run = RU_RunOpen(&game.host, 1, 2, RU_ABI);
    expect(run != nullptr, "a Plan with LF line endings opens");
    spit(dir / "stop.flag", "");
    spit(dir / "play.flag", "");
    game.sync();
    RU_RunStep(run, &game.snap, &game.host, &game.result);
    expect(slurp(dir / "result.txt") == "cancel\r\n" && game.count("qa play") == 0,
           "stop.flag before the start cancels the Plan");
    RU_RunClose(run);
}
void runDirectoryRefusals(const fs::path& work) {
    Game game(nullptr);
    fs::path dir = freshRun(work, "bad-plan");
    spit(dir / "plan.txt", "0 key F9 120 0\r\n");
    expect(!RU_RunOpen(&game.host, 1, 2, RU_ABI) && !fs::exists(dir / "game.ready") && game.lines.empty(),
           "an unusable Plan leaves no game.ready and no Trace");
    dir = freshRun(work, "no-plan");
    expect(!RU_RunOpen(&game.host, 1, 2, RU_ABI), "a run directory without a Plan does not open");
    dir = freshRun(work, "version");
    spit(dir / "plan.txt", "0 end - 0 0\r\n");
    expect(!RU_RunOpen(&game.host, 1, 2, RU_ABI + 1) && !fs::exists(dir / "game.ready"),
           "another interface version does not open");
    SetEnvironmentVariableW(RU_BuildMarker(), nullptr);
    expect(!RU_RunOpen(&game.host, 1, 2, RU_ABI), "without the run directory variable nothing opens");
    expect(RU_RunStep(nullptr, &game.snap, &game.host, &game.result) == -1 &&
               RU_RunDescribe(nullptr, &game.snap, &game.host) == 0,
           "a null run is refused");
}

#include "native_checks.inl"
#include "rts_checks.inl"
#include "focus.inl"
#include "reference_runs.inl"
#include "replay.inl"
}

int main(int argc, char** argv) {
    if (argc == 3 && !std::strcmp(argv[1], "--replay")) return replay(argv[2]);
    const fs::path work = fs::absolute(argc > 1 ? argv[1] : "executor-work");

    planReplaysEachActionOnItsFrame();
    resultReportsPlanFrameAndExecutedFrame();
    keyIsDownForOneLogicFrame();
    modifierChord();
    actionWaitsWhileInputIsNotAllowed();
    planStartsOnThePlaySignal();
    nothingRunsOutsideSinglePlayer();

    selectTakesTheFirstOwnUnitOfThatType();
    selectFails("not-selectable", 1, false, 0);
    selectFails("not-selectable", 0, true, 1);
    selectFails("selection-failed", -1, true, 1);

    pointerActions();
    rightClickUsesLastAcceptedPoint();
    pointerOutsideTheView("0 click - 100 31\n1 end - 0 0\n");
    pointerOutsideTheView("0 move - -1 100\n1 end - 0 0\n");
    pointerOutsideTheView("0 click - 1280 100\n1 end - 0 0\n");
    pointerOutsideTheView("0 move - 100 720\n1 end - 0 0\n");

    mapProjectsACellNextToAUnit();
    projectionFails("a cell that is not on screen fails", 0, {}, "projection-failed", 0);
    projectionFails("a cell where nothing can be picked fails", -1, {640, 360, 0, 0}, "projection-failed", 0);
    projectionFails("a pick that lands on another cell fails and is traced", 1, {640, 360, 42, 50},
                    "projection-failed", 1);
    projectionFails("a projection without the unit fails", 1, {640, 360, 41, 50}, "projection-failed", 0, false);
    projectionFails("a projected point outside the view fails", 1, {640, 20, 41, 50}, "outside-view", 1);

    badActions();
    missingCallbackIsUnsupported();
    dumpDescribesTheStateAfterTheHostStep();
    stopCancelsAndLeavesTheGame();
    completedPlanLeavesExactlyTwoEndMarkers();
    planLimits();
    interfaceRefusesWhatItCannotRead();

    runDirectoryHandshake(work);
    runDirectoryCancel(work);
    runDirectoryRefusals(work);

    nativeChecks();
    rtsChecks();
    actionsRunWithoutTheForeground();
    hostThatDoesNotReportFocusBehavesAsBefore();
    focusChangesAreTracedOnce();
    otherGatesStillBlockInTheBackground();

    std::printf("%d executor checks passed\n", passed);
    return referenceRuns();
}
