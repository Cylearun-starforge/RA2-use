// Included by executor_checks.cpp.
//
// Checks of the player-level native Actions and the state query, through the
// host interface with a fake host. Expected Trace lines are literals.

// The fake host with a visible battlefield, a sidebar and the native callbacks.
// It records what the executor asked for and answers from plain fields.
struct NativeGame : Game {
    std::vector<RU_Target> visible;
    std::vector<RU_Build> build;
    std::vector<std::string> calls; // what reached the host, in order
    int selectUnitsAnswer = 1, orderAnswer = RU_ORDER_ACCEPTED;

    static NativeGame* self(void* user) { return static_cast<NativeGame*>(static_cast<Game*>(user)); }
    static int __cdecl selectUnits(void* user, const int* ids, int count, int add) {
        std::string call = add ? "add" : "select";
        for (int i = 0; i < count; ++i) call += " " + std::to_string(ids[i]);
        self(user)->calls.push_back(call);
        return self(user)->selectUnitsAnswer;
    }
    static int __cdecl orderMove(void* user, int x, int y) {
        self(user)->calls.push_back("move " + std::to_string(x) + "," + std::to_string(y));
        return self(user)->orderAnswer;
    }
    static int __cdecl orderAttack(void* user, int id) {
        self(user)->calls.push_back("attack " + std::to_string(id));
        return self(user)->orderAnswer;
    }
    static int __cdecl produce(void* user, const char* type) {
        self(user)->calls.push_back(std::string("produce ") + type);
        return self(user)->orderAnswer;
    }
    static int __cdecl place(void* user, const char* type, int x, int y) {
        self(user)->calls.push_back(std::string("place ") + type + " " + std::to_string(x) + "," + std::to_string(y));
        return self(user)->orderAnswer;
    }
    static int __cdecl deploy(void* user) {
        self(user)->calls.push_back("deploy");
        return self(user)->orderAnswer;
    }
    static int __cdecl camera(void* user, int id, int x, int y) {
        self(user)->calls.push_back("camera " + std::to_string(id) + " " + std::to_string(x) + "," + std::to_string(y));
        return self(user)->orderAnswer;
    }
    static int __cdecl combat(void* user, int kind, int x, int y) {
        const char* name = kind == RU_KIND_STOP ? "stop" : kind == RU_KIND_GUARD ? "guard" :
                           kind == RU_KIND_SCATTER ? "scatter" : kind == RU_KIND_ATTACK_MOVE ? "attack-move" : "?";
        self(user)->calls.push_back(std::string(name) + " " + std::to_string(x) + "," + std::to_string(y));
        return self(user)->orderAnswer;
    }

    static int __cdecl group(void* user, int kind, int number) {
        const char* name = kind == RU_KIND_GROUP_SET ? "set " : "select group ";
        self(user)->calls.push_back(name + std::to_string(number));
        return self(user)->orderAnswer;
    }

    static int __cdecl building(void* user, int kind, int id) {
        const char* name = kind == RU_KIND_SELL ? "sell " : kind == RU_KIND_REPAIR ? "repair " :
                           kind == RU_KIND_TOGGLE_POWER ? "power " : kind == RU_KIND_PRIMARY ? "primary " : "?";
        self(user)->calls.push_back(name + std::to_string(id));
        return self(user)->orderAnswer;
    }

    static int __cdecl production(void* user, int kind, const char* type) {
        self(user)->calls.push_back(std::string(kind == RU_KIND_SUSPEND ? "suspend " : "abandon ") + type);
        return self(user)->orderAnswer;
    }

    static int __cdecl fireSuperweapon(void* user, const char* type, int x, int y) {
        self(user)->calls.push_back(std::string("fire ") + type + " " + std::to_string(x) + "," + std::to_string(y));
        return self(user)->orderAnswer;
    }

    explicit NativeGame(const char* plan) : Game(plan) {
        host.selectUnits = selectUnits;
        host.orderMove = orderMove;
        host.orderAttack = orderAttack;
        host.produce = produce;
        host.place = place;
        host.deploy = deploy;
        host.camera = camera;
        host.combat = combat;
        host.group = group;
        host.building = building;
        host.production = production;
        host.fireSuperweapon = fireSuperweapon;
    }
    void sync() {
        Game::sync();
        snap.visible = visible.data();
        snap.visibleCount = int(visible.size());
        snap.build = build.data();
        snap.buildCount = int(build.size());
    }
    int paint() {
        sync();
        return RU_Step(context, &snap, &signals, &host, &result);
    }
    void run(int frames) {
        for (int i = 0; i < frames; ++i) {
            paint();
            ++snap.frame;
        }
    }
};
RU_Target target(int id, const char* type, int x, int y, int side = RU_SIDE_ENEMY, int health = 300, int strength = 300) {
    RU_Target t{id, health, strength, {}, x, y, side};
    strncpy_s(t.type, type, _TRUNCATE);
    return t;
}
RU_Build offer(const char* type, int state = RU_BUILD_AVAILABLE) {
    RU_Build b{{}, state};
    strncpy_s(b.type, type, _TRUNCATE);
    return b;
}

// `select-id 12 0 0` -> `select-id arg=12`: the head of the Action's Trace line.
std::string action_head(const char* action) {
    std::istringstream in(action);
    std::string verb, arg;
    in >> verb >> arg;
    return verb + " arg=" + arg;
}

bool startsWithText(const std::string& text, const char* prefix) { return !text.rfind(prefix, 0); }

void selectByIdReplacesTheSelection() {
    NativeGame game("0 select-id 12 0 0\n1 select-id 11,12 0 0\n2 end - 0 0\n");
    game.owned = {unit(11, "E1", 40, 50), unit(12, "E1", 41, 50), unit(13, "MTNK", 42, 50)};
    game.run(3);
    expect(game.calls == std::vector<std::string>{"select 12", "select 11 12"},
           "select-id asks the host to select exactly the named own units");
    const Lines expected{
        "100 qa play",
        "100 qa action=select-id arg=12 due=0 elapsed=0",
        "100 qa native=select-id units=12 result=accepted",
        "101 qa action=select-id arg=11,12 due=1 elapsed=1",
        "101 qa native=select-id units=11,12 result=accepted",
        "102 qa action=end arg=- due=2 elapsed=2",
        "102 qa finished result=complete",
    };
    expect(game.lines == expected, "select-id leaves its Action line and its outcome in the Trace");
}

// A refused Action: the Plan ends there with the reason, the Action after it
// never runs, and the host is asked `calls` times (0 = decided on the snapshot).
template <typename Setup>
void refused(const char* what, const char* action, const char* nativeLine, const char* reason, size_t calls,
             Setup setup) {
    NativeGame game((std::string("0 ") + action + "\n1 select-id 11 0 0\n2 end - 0 0\n").c_str());
    expect(game.context != nullptr, "the Plan parses");
    game.owned = {unit(11, "E1", 40, 50), unit(12, "E1", 41, 50)};
    game.selected = {game.owned[0]};
    game.visible = {target(77, "HTNK", 45, 50), target(78, "E2", 46, 50, RU_SIDE_ALLY)};
    setup(game);
    game.run(4);
    Lines expected{"100 qa play", std::string("100 qa action=") + action_head(action) + " due=0 elapsed=0"};
    if (nativeLine) expected.push_back(std::string("100 ") + nativeLine);
    expected.push_back(std::string("100 qa finished result=") + reason);
    if (game.lines != expected)
        for (const auto& l : game.lines) std::printf("  %s\n", l.c_str());
    expect(game.lines == expected && game.finished(reason), what);
    expect(game.calls.size() == calls, "a refused Action is not retried and nothing follows it");
}
void none(NativeGame&) {}

void selectByIdRefusals() {
    refused("selecting a visible enemy unit is refused as not owned", "select-id 77 0 0",
            "qa native=select-id units=77 result=not-owned", "not-owned", 0, none);
    refused("one foreign unit among own ones refuses the whole selection", "select-id 11,78 0 0",
            "qa native=select-id units=11,78 result=not-owned", "not-owned", 0, none);
    refused("an ID the player cannot see is unknown, whether it exists or not", "select-id 999 0 0",
            "qa native=select-id units=999 result=unknown-id", "unknown-id", 0, none);
    refused("a unit the engine does not let the player select now", "select-id 12 0 0",
            "qa native=select-id units=12 result=not-selectable", "not-selectable", 1,
            [](NativeGame& g) { g.selectUnitsAnswer = 0; });
    refused("a selection that did not take effect", "select-id 12 0 0",
            "qa native=select-id units=12 result=selection-failed", "selection-failed", 1,
            [](NativeGame& g) { g.selectUnitsAnswer = -1; });
    refused("a host without the callback", "select-id 12 0 0", nullptr, "unsupported", 0,
            [](NativeGame& g) { g.host.selectUnits = nullptr; });
    refused("a host built against the first interface has no native callbacks", "select-id 12 0 0", nullptr,
            "unsupported", 0, [](NativeGame& g) { g.host.size = RU_SIZE_THROUGH(RU_Host, queueExit); });
    for (const char* action : {"select-id - 0 0", "select-id 0 0 0", "select-id 11,,12 0 0", "select-id 11, 0 0",
                               "select-id 011 0 0", "select-id 11,11 0 0", "select-id E1 0 0", "select-id -5 0 0",
                               "select-id 0x4A8BF0 0 0", "select-id 99999999999 0 0", "select-id 11 1 0",
                               "select-id 1,2,3,4,5,6,7,8,9 0 0"})
        refused(action, action, nullptr, "bad-action", 0, none);
}

void selectAddKeepsTheSelection() {
    NativeGame game("0 select-id 11 0 0\n1 select-add 12,13 0 0\n2 end - 0 0\n");
    game.owned = {unit(11, "E1", 40, 50), unit(12, "E1", 41, 50), unit(13, "MTNK", 42, 50)};
    game.run(3);
    expect(game.calls == std::vector<std::string>{"select 11", "add 12 13"},
           "select-add asks the host to add the named own units to the selection");
    expect(game.finished("complete") && game.lines[4] == "101 qa native=select-add units=12,13 result=accepted",
           "select-add is traced under its own verb");
    refused("adding a visible enemy unit to the selection is refused", "select-add 77 0 0",
            "qa native=select-add units=77 result=not-owned", "not-owned", 0, none);
}

void moveToOrdersTheSelectionToACell() {
    NativeGame game("0 move-to - 45 52\n1 end - 0 0\n");
    game.owned = {unit(11, "E1", 40, 50), unit(12, "E1", 41, 50)};
    game.selected = game.owned;
    game.paint();
    expect(game.calls == std::vector<std::string>{"move 45,52"}, "move-to hands the cell to the host");
    expect(game.lines.back() == "100 qa native=move-to units=2 cell=45,52 result=accepted",
           "move-to traces how many units were ordered, the cell and the outcome");
    expect(game.result.executed == 1 && game.result.due == 0 && game.result.frame == 100 &&
               game.result.state == RU_STATE_PLAYING && game.result.release == 0 && game.result.pointerX == 200,
           "the result names the frame the order was issued on; the simulated pointer is not involved");
}
void moveToRefusals() {
    refused("an order with nothing selected", "move-to - 45 52", "qa native=move-to units=0 cell=45,52 result=no-selection",
            "no-selection", 0, [](NativeGame& g) { g.selected.clear(); });
    refused("an order while a unit of another player is selected", "move-to - 45 52",
            "qa native=move-to units=1 cell=45,52 result=not-owned", "not-owned", 0,
            [](NativeGame& g) { g.selected = {unit(77, "HTNK", 45, 50)}; });
    refused("the movement destination is fogged or shrouded", "move-to - 45 52",
            "qa native=move-to units=1 cell=45,52 result=not-visible", "not-visible", 1,
            [](NativeGame& g) { g.orderAnswer = RU_ORDER_NOT_VISIBLE; });
    refused("a move the engine does not allow", "move-to - 45 52", "qa native=move-to units=1 cell=45,52 result=refused",
            "refused", 1, [](NativeGame& g) { g.orderAnswer = RU_ORDER_REFUSED; });
    refused("the host finds a selected unit that is not the player's", "move-to - 45 52",
            "qa native=move-to units=1 cell=45,52 result=not-owned", "not-owned", 1,
            [](NativeGame& g) { g.orderAnswer = RU_ORDER_NOT_OWNED; });
    refused("an answer the interface does not define counts as refused", "move-to - 45 52",
            "qa native=move-to units=1 cell=45,52 result=refused", "refused", 1,
            [](NativeGame& g) { g.orderAnswer = 7; });
    refused("a host without the callback", "move-to - 45 52", nullptr, "unsupported", 0,
            [](NativeGame& g) { g.host.orderMove = nullptr; });
    for (const char* action : {"move-to - -1 52", "move-to - 45 512", "move-to - 512 0", "move-to E1 45 52"})
        refused(action, action, nullptr, "bad-action", 0, none);
    NativeGame edge("0 move-to - 0 511\n1 end - 0 0\n");
    edge.owned = edge.selected = {unit(11, "E1", 40, 50)};
    edge.run(2);
    expect(edge.finished("complete") && edge.calls == std::vector<std::string>{"move 0,511"},
           "cells run from 0 to 511");
}

void attackOrdersTheSelectionAtAVisibleTarget() {
    NativeGame game("0 attack-id 77 0 0\n1 end - 0 0\n");
    game.owned = {unit(11, "E1", 40, 50), unit(12, "E1", 41, 50)};
    game.selected = {game.owned[1]};
    game.visible = {target(77, "HTNK", 45, 50)};
    game.run(2);
    expect(game.calls == std::vector<std::string>{"attack 77"}, "attack-id hands the visible target to the host");
    expect(game.finished("complete") && game.lines[2] == "100 qa native=attack-id units=1 target=77 result=accepted",
           "attack-id traces how many units were ordered, the target and the outcome");
}
void attackRefusals() {
    // The fixture sees enemy 77 and ally 78. 500 stands for a unit in the fog:
    // the host does not list it, so the executor cannot tell it from no unit.
    refused("a target in the fog is refused as not visible", "attack-id 500 0 0",
            "qa native=attack-id units=1 target=500 result=not-visible", "not-visible", 0, none);
    refused("a target that became hidden between snapshot and order", "attack-id 77 0 0",
            "qa native=attack-id units=1 target=77 result=not-visible", "not-visible", 1,
            [](NativeGame& g) { g.orderAnswer = RU_ORDER_NOT_VISIBLE; });
    refused("ordering an enemy unit to attack is refused as not owned", "attack-id 78 0 0",
            "qa native=attack-id units=1 target=78 result=not-owned", "not-owned", 0,
            [](NativeGame& g) { g.selected = {unit(77, "HTNK", 45, 50)}; });
    refused("an attack with nothing selected", "attack-id 77 0 0",
            "qa native=attack-id units=0 target=77 result=no-selection", "no-selection", 0,
            [](NativeGame& g) { g.selected.clear(); });
    refused("own units are not targets", "attack-id 12 0 0", "qa native=attack-id units=1 target=12 result=own-target",
            "own-target", 0, none);
    refused("an attack the engine does not allow, such as out of reach or no weapon", "attack-id 77 0 0",
            "qa native=attack-id units=1 target=77 result=refused", "refused", 1,
            [](NativeGame& g) { g.orderAnswer = RU_ORDER_REFUSED; });
    refused("a host that supplies no visible list sees nothing", "attack-id 77 0 0",
            "qa native=attack-id units=1 target=77 result=not-visible", "not-visible", 0,
            [](NativeGame& g) { g.snap.size = int(offsetof(RU_Snapshot, focus)); });
    refused("a host built for Logical focus only supplies no visible list either", "attack-id 77 0 0",
            "qa native=attack-id units=1 target=77 result=not-visible", "not-visible", 0,
            [](NativeGame& g) { g.snap.size = RU_SIZE_THROUGH(RU_Snapshot, focus); });
    refused("a size that covers the native fields only in part reads none of them", "attack-id 77 0 0",
            "qa native=attack-id units=1 target=77 result=not-visible", "not-visible", 0,
            [](NativeGame& g) { g.snap.size = RU_SIZE_THROUGH(RU_Snapshot, buildCount) - 4; });
    refused("a host without the callback", "attack-id 77 0 0", nullptr, "unsupported", 0,
            [](NativeGame& g) { g.host.orderAttack = nullptr; });
    for (const char* action : {"attack-id HTNK 0 0", "attack-id 77,78 0 0", "attack-id 77 45 50", "attack-id - 0 0",
                               "attack-id 0x6FCDB0 0 0"})
        refused(action, action, nullptr, "bad-action", 0, none);
}

void produceStartsWhatTheSidebarOffers() {
    NativeGame game("0 produce e1 0 0\n1 end - 0 0\n");
    game.build = {offer("GAPOWR"), offer("E1")};
    game.run(2);
    expect(game.calls == std::vector<std::string>{"produce E1"},
           "produce hands the host the type as the sidebar names it");
    expect(game.finished("complete") && game.lines[2] == "100 qa native=produce type=E1 result=accepted",
           "produce traces the type and the outcome");
}
void produceRefusals() {
    auto sidebar = [](NativeGame& g) { g.build = {offer("GAPOWR", RU_BUILD_READY), offer("E1")}; };
    refused("a type the player's sidebar does not offer", "produce HTNK 0 0",
            "qa native=produce type=HTNK result=not-buildable", "not-buildable", 0, sidebar);
    refused("an enemy's type seen on the battlefield is still not buildable", "produce E2 0 0",
            "qa native=produce type=E2 result=not-buildable", "not-buildable", 0, sidebar);
    refused("a host that supplies no sidebar offers nothing", "produce E1 0 0",
            "qa native=produce type=E1 result=not-buildable", "not-buildable", 0,
            [](NativeGame& g) { g.snap.size = RU_SIZE_THROUGH(RU_Snapshot, focus); });
    refused("production the engine does not start, such as no money or a busy factory", "produce E1 0 0",
            "qa native=produce type=E1 result=refused", "refused", 1, [sidebar](NativeGame& g) {
                sidebar(g);
                g.orderAnswer = RU_ORDER_REFUSED;
            });
    refused("a host without the callback", "produce E1 0 0", nullptr, "unsupported", 0, [sidebar](NativeGame& g) {
        sidebar(g);
        g.host.produce = nullptr;
    });
    refused("an address is just a type nobody offers", "produce 0x4C6970 0 0",
            "qa native=produce type=0x4C6970 result=not-buildable", "not-buildable", 0, sidebar);
    for (const char* action : {"produce - 0 0", "produce E1 1 0", "produce E1 0 2", "produce E1=1 0 0"})
        refused(action, action, nullptr, "bad-action", 0, sidebar);
}

void placePutsAFinishedBuildingOnACell() {
    NativeGame game("0 place gapowr 45 52\n1 end - 0 0\n");
    game.build = {offer("GAPOWR", RU_BUILD_READY), offer("E1")};
    game.run(2);
    expect(game.calls == std::vector<std::string>{"place GAPOWR 45,52"},
           "place hands the host the finished building and the cell");
    expect(game.finished("complete") && game.lines[2] == "100 qa native=place type=GAPOWR cell=45,52 result=accepted",
           "place traces the type, the cell and the outcome");
}
void placeRefusals() {
    auto sidebar = [](NativeGame& g) {
        g.build = {offer("GAPOWR", RU_BUILD_READY), offer("GAPILE", RU_BUILD_PRODUCING), offer("GAREFN")};
    };
    auto answering = [sidebar](int answer) {
        return [sidebar, answer](NativeGame& g) {
            sidebar(g);
            g.orderAnswer = answer;
        };
    };
    refused("a building still in production cannot be placed", "place GAPILE 45 52",
            "qa native=place type=GAPILE cell=45,52 result=not-ready", "not-ready", 0, sidebar);
    refused("a building that was never ordered cannot be placed", "place GAREFN 45 52",
            "qa native=place type=GAREFN cell=45,52 result=not-ready", "not-ready", 0, sidebar);
    refused("a type the player's sidebar does not offer", "place NAPOWR 45 52",
            "qa native=place type=NAPOWR cell=45,52 result=not-buildable", "not-buildable", 0, sidebar);
    refused("a cell the engine does not accept, such as blocked or too far from the base", "place GAPOWR 45 52",
            "qa native=place type=GAPOWR cell=45,52 result=refused", "refused", 1, answering(RU_ORDER_REFUSED));
    refused("a cell under the shroud", "place GAPOWR 45 52",
            "qa native=place type=GAPOWR cell=45,52 result=not-visible", "not-visible", 1,
            answering(RU_ORDER_NOT_VISIBLE));
    refused("a host without the callback", "place GAPOWR 45 52", nullptr, "unsupported", 0, [sidebar](NativeGame& g) {
        sidebar(g);
        g.host.place = nullptr;
    });
    for (const char* action : {"place - 45 52", "place GAPOWR -1 52", "place GAPOWR 45 512", "place GA/POWR 45 52"})
        refused(action, action, nullptr, "bad-action", 0, sidebar);
}

void deployOrdersTheSelectionToDeploy() {
    NativeGame game("0 deploy - 0 0\n1 end - 0 0\n");
    game.owned = {unit(11, "AMCV", 40, 50)};
    game.selected = game.owned;
    game.run(2);
    expect(game.calls == std::vector<std::string>{"deploy"}, "deploy asks the host to deploy the current selection");
    expect(game.finished("complete") && game.lines[2] == "100 qa native=deploy units=1 result=accepted",
           "deploy traces how many units were ordered and the outcome");
}
void deployRefusals() {
    refused("a deploy order with nothing selected", "deploy - 0 0",
            "qa native=deploy units=0 result=no-selection", "no-selection", 0,
            [](NativeGame& g) { g.selected.clear(); });
    refused("a deploy order while a foreign unit is selected", "deploy - 0 0",
            "qa native=deploy units=1 result=not-owned", "not-owned", 0,
            [](NativeGame& g) { g.selected = {unit(77, "HTNK", 45, 50)}; });
    refused("a deploy order the engine refuses, such as blocked terrain or non-deployable unit", "deploy - 0 0",
            "qa native=deploy units=1 result=refused", "refused", 1,
            [](NativeGame& g) { g.orderAnswer = RU_ORDER_REFUSED; });
    refused("a host without the deploy callback", "deploy - 0 0", nullptr, "unsupported", 0,
            [](NativeGame& g) { g.host.deploy = nullptr; });
    refused("a host built before deploy was added has a shorter RU_Host", "deploy - 0 0", nullptr, "unsupported", 0,
            [](NativeGame& g) { g.host.size = RU_SIZE_THROUGH(RU_Host, place); });
    for (const char* action : {"deploy AMCV 0 0", "deploy - 1 0", "deploy - 0 1"})
        refused(action, action, nullptr, "bad-action", 0, none);
}

void fillState(NativeGame& game) {
    game.snap.money = 9925;
    game.owned = {unit(11, "E1", 40, 50, 90, 125), unit(12, "MTNK", 41, 50, 300, 300)};
    game.selected = {game.owned[1]};
    game.visible = {target(77, "HTNK", 45, 50, RU_SIDE_ENEMY, 280, 400), target(78, "E2", 46, 50, RU_SIDE_ALLY, 100, 100),
                    target(79, "CAOILD", 47, 51, RU_SIDE_NEUTRAL, 1000, 1000)};
    game.build = {offer("GAPOWR", RU_BUILD_READY), offer("GAPILE", RU_BUILD_PRODUCING), offer("E1")};
    game.sync();
}
void stateQueryReturnsWhatThePlayerSees() {
    NativeGame game("0 end - 0 0\n");
    fillState(game);
    const std::string expected =
        "{\"frame\":100,\"money\":9925,"
        "\"owned\":[{\"id\":11,\"type\":\"E1\",\"x\":40,\"y\":50,\"health\":90,\"strength\":125,\"selected\":false},"
        "{\"id\":12,\"type\":\"MTNK\",\"x\":41,\"y\":50,\"health\":300,\"strength\":300,\"selected\":true}],"
        "\"selected\":[12],"
        "\"visible\":[{\"id\":77,\"type\":\"HTNK\",\"x\":45,\"y\":50,\"health\":280,\"strength\":400,\"side\":\"enemy\"},"
        "{\"id\":78,\"type\":\"E2\",\"x\":46,\"y\":50,\"health\":100,\"strength\":100,\"side\":\"ally\"},"
        "{\"id\":79,\"type\":\"CAOILD\",\"x\":47,\"y\":51,\"health\":1000,\"strength\":1000,\"side\":\"neutral\"}],"
        "\"build\":[{\"type\":\"GAPOWR\",\"state\":\"ready\"},{\"type\":\"GAPILE\",\"state\":\"producing\"},"
        "{\"type\":\"E1\",\"state\":\"available\"}]}";
    char text[2048];
    const int length = RU_State(&game.snap, text, sizeof text);
    if (text != expected) std::printf("  %s\n", text);
    expect(length == int(expected.size()) && text == expected,
           "the state query lists own units, money, the selection, visible targets and the sidebar as JSON");
    expect(RU_State(&game.snap, nullptr, 0) == length, "without a buffer it reports the length needed");
    char small[16];
    expect(RU_State(&game.snap, small, sizeof small) == length && std::strlen(small) == 15 &&
               !expected.compare(0, 15, small),
           "a short buffer gets a terminated prefix and the full length");
    expect(RU_State(nullptr, text, sizeof text) == -1, "a missing snapshot is refused");
}
void stateReportsPowerAndTacticalViewWhenTheHostProvidesThem() {
    NativeGame game("0 state inspect 0 0\n1 end - 0 0\n");
    fillState(game);
    RU_Superweapon nuke{"NukeSpecial", 0, 5400, 1};
    RU_Observation view{};
    view.superweapons = &nuke;
    view.superweaponCount = 1;
    view.size = sizeof view;
    view.power = {125, 190, 1};
    view.viewport = {1112, 688, {38, 42}, {76, 44}, {57, 43}};
    game.snap.observation = &view;
    char text[2048];
    RU_State(&game.snap, text, sizeof text);
    expect(std::strstr(text, R"("power":{"produced":125,"consumed":190,"low":true})") &&
               std::strstr(text, R"("viewport":{"width":1112,"height":688,"topLeft":{"x":38,"y":42},)"
                                 R"("bottomRight":{"x":76,"y":44},"center":{"x":57,"y":43}})"),
           "power and the tactical view are independent of panel size");
    game.run(2);
    expect(game.count("qa power produced=125 drain=190 low=1") == 1 &&
               game.count("qa sw=NukeSpecial left=0 recharge=5400 ready=1") == 1 &&
               !game.count("weapon=") && !game.count("consumed="),
           "state Trace cannot count as a shot or a consumed click");
    game.snap.size = RU_SIZE_THROUGH(RU_Snapshot, buildCount);
    RU_State(&game.snap, text, sizeof text);
    expect(std::strstr(text, "HTNK") && std::strstr(text, "GAPOWR") && !std::strstr(text, "power"),
           "an ABI 1 native host keeps visibility and sidebar without reporting newer fields");
}
void stateQueryShowsNothingTheHostDidNotList() {
    NativeGame game("0 end - 0 0\n");
    fillState(game);
    // A host built against the first interface: no visible list, no sidebar.
    game.snap.size = int(offsetof(RU_Snapshot, focus));
    char text[1024];
    RU_State(&game.snap, text, sizeof text);
    expect(std::strstr(text, "\"visible\":[],\"build\":[]}") != nullptr && !std::strstr(text, "HTNK"),
           "what the host did not list as visible is not in the state");
    // Type names are data from the host: anything outside a type ID is not copied.
    game.snap.size = sizeof game.snap;
    game.visible = {target(77, "A\"B text=x", 45, 50)};
    game.sync();
    RU_State(&game.snap, text, sizeof text);
    expect(std::strstr(text, "\"type\":\"A?B?text?x\"") != nullptr, "a type name cannot break the format");
    game.snap.singlePlayer = 0;
    expect(RU_State(&game.snap, text, sizeof text) < 0, "even a direct state query requires single player");
}

void stateMasksAnUnseenTargetAndUsesOnlyTheVisibleDisguise() {
    NativeGame game("0 state inspect 0 0\n1 end - 0 0\n");
    game.owned = {unit(11, "E1", 40, 50), unit(12, "MTNK", 41, 50)};
    // The host saw a half-health 200 HP spy disguised as a 120 HP conscript.
    game.visible = {target(77, "E2", 45, 50, RU_SIDE_ALLY, 60, 120)};
    game.selected = {unit(77, "SPY", 45, 50, 100, 200), unit(999, "HIDDEN", 15, 17)};
    RU_UnitState units[] = {{"Guard", 999, RU_RANK_ROOKIE, -1, -1}, {"Attack", 77, RU_RANK_ELITE, 3, 9}};
    RU_Observation observation{};
    observation.size = sizeof observation;
    observation.units = units;
    game.snap.observation = &observation;
    game.sync();
    char text[2048];
    RU_State(&game.snap, text, sizeof text);
    expect(std::strstr(text, R"("mission":"Guard","targetId":0,"veterancy":"rookie","ammo":-1,"group":-1)") &&
               std::strstr(text, R"("mission":"Attack","targetId":77,"veterancy":"elite","ammo":3,"group":9)") &&
               std::strstr(text, R"("selected":[77])") &&
               std::strstr(text, R"("type":"E2","x":45,"y":50,"health":60,"strength":120,"side":"ally")") &&
               !std::strstr(text, "999") && !std::strstr(text, "SPY"),
           "only own units get mission details, only known targets get IDs, and selected data cannot unmask a disguise");
    game.run(2);
    expect(game.count("targetId=77") == 1 && game.count("targetId=0") == 1 &&
               !game.count("999") && !game.count("SPY"),
           "the Plan's state Action applies the same mask as the JSON query");
}

void dumpUsesOnlyKnownSelectionsAndPanelTargets() {
    NativeGame game("0 dump inspect 0 0\n1 end - 0 0\n");
    game.visible = {target(77, "E2", 45, 50, RU_SIDE_ALLY, 60, 120)};
    game.selected = {unit(77, "SPY", 45, 50, 100, 200), unit(999, "HIDDEN", 75, 80)};
    game.snap.targetId = 999;
    game.snap.targetX = 75;
    game.snap.targetY = 80;
    game.paint();
    expect(RU_Describe(game.context, &game.snap, &game.host) &&
               game.count("selected=1") == 1 && game.count("target=0 cell=0,0") == 1 &&
               game.count("qa unit=E2 id=77 cell=45,50 hp=60 max=120") == 1 &&
               !game.count("SPY") && !game.count("999") && !game.count("HIDDEN"),
           "a screenshot dump cannot expose a hidden selection, its panel target or a disguise");
}

void stateFiltersOutSelectedIdsNeitherOwnedNorVisible() {
    NativeGame game("0 state check 0 0\n1 end - 0 0\n");
    game.snap.money = 9925;
    game.owned = {unit(11, "E1", 40, 50), unit(12, "MTNK", 41, 50)};
    game.visible = {target(77, "HTNK", 45, 50)};
    // 12 is owned, 77 is visible non-owned, 500 is under fog/unseen.
    game.selected = {game.owned[1], unit(77, "HTNK", 45, 50), unit(500, "FOGGED", 99, 99)};
    game.sync();
    char text[1024];
    RU_State(&game.snap, text, sizeof text);
    expect(std::strstr(text, "\"selected\":[12,77],") != nullptr && !std::strstr(text, "500"),
           "RU_State includes only owned or visible IDs in selected");
    game.run(2);
    expect(game.lines[2] == "100 qa state=check money=9925 owned=2 selected=2 visible=1 build=0",
           "qa state counts only owned or visible IDs in selected");
}

void stateActionWritesTheStateToTheTrace() {
    NativeGame game("0 state before 0 0\n1 end - 0 0\n");
    fillState(game);
    game.run(2);
    const Lines expected{
        "100 qa play",
        "100 qa action=state arg=before due=0 elapsed=0",
        "100 qa state=before money=9925 owned=2 selected=1 visible=3 build=3",
        "100 qa own=E1 id=11 cell=40,50 hp=90 max=125 selected=0",
        "100 qa own=MTNK id=12 cell=41,50 hp=300 max=300 selected=1",
        "100 qa seen=HTNK id=77 cell=45,50 hp=280 max=400 side=enemy",
        "100 qa seen=E2 id=78 cell=46,50 hp=100 max=100 side=ally",
        "100 qa seen=CAOILD id=79 cell=47,51 hp=1000 max=1000 side=neutral",
        "100 qa offer=GAPOWR state=ready",
        "100 qa offer=GAPILE state=producing",
        "100 qa offer=E1 state=available",
        "101 qa action=end arg=- due=1 elapsed=1",
        "101 qa finished result=complete",
    };
    if (game.lines != expected)
        for (const auto& l : game.lines) std::printf("  %s\n", l.c_str());
    expect(game.lines == expected && game.calls.empty(), "state writes what the player sees and asks the host nothing");
}
void stateActionRefusals() {
    for (const char* action : {"state - 0 0", "state before 1 0", "state before 0 1", "state text=x 0 0",
                               "state a,b 0 0"})
        refused(action, action, nullptr, "bad-action", 0, none);
}
// Trace rules for new lines (docs/executor.md): Verification and scenario checks
// count these, so no native line may look like them.
void nativeTraceKeepsOutOfTheCountedLines() {
    NativeGame game("0 select-id 11 0 0\n1 select-add 12 0 0\n2 deploy - 0 0\n3 move-to - 45 52\n4 attack-id 77 0 0\n"
                    "5 produce E1 0 0\n6 place GAPOWR 45 52\n7 state all 0 0\n8 end - 0 0\n");
    fillState(game);
    game.visible.push_back(target(80, "cost=1 text=x dump=y", 1, 1));
    game.run(9);
    expect(game.finished("complete") && game.calls.size() == 7, "a Plan with every native kind completes");
    int actions = 0;
    for (const auto& line : game.lines) {
        const std::string text = line.substr(line.find(' ') + 1);
        const bool action = startsWithText(text, "qa action=");
        actions += action;
        for (const char* counted : {" rendered=1", "text=", "cost=", "weapon=", "cast type=", "fire caster=", "dump=",
                                    " qa radio "})
            expect(text.find(counted) == std::string::npos, counted);
        expect(action || (!startsWithText(text, "qa finished ") && !startsWithText(text, "qa exit ")) ||
                   text == "qa finished result=complete",
               "no native line looks like an end marker");
    }
    expect(actions == 9 && game.count("qa finished ") == 1, "one Action line per Action and one finished line");
}

// ---- Snapshot versions ----
// The first version of RU_Snapshot, copied from the RU_ABI 1 header as tickets 2
// and 4 found it. A host built against it declares this size and fills only this.
struct FirstSnapshot {
    int size, frame, singlePlayer, inputAllowed, viewWidth, viewHeight, money;
    const RU_Unit* owned;
    int ownedCount;
    const RU_Unit* selected;
    int selectedCount;
    int aiming, draws, targetId, targetX, targetY;
    const RU_Text* texts;
    int textCount;
};
// With 8-byte pointers FirstSnapshot ends in four bytes of padding. A field
// placed there would be read from bytes an old host never wrote.
static_assert(offsetof(RU_Snapshot, focus) >= sizeof(FirstSnapshot),
              "a field added to RU_Snapshot lies inside the first version's padding");
static_assert(offsetof(RU_Snapshot, textCount) == offsetof(FirstSnapshot, textCount),
              "the first version's fields must not move");

// A host built against the first header, which did not zero its snapshot: every
// byte it did not assign, padding included, holds something else. 2 is both
// RU_FOCUS_BACKGROUND and a plausible count, so a field read from there shows.
void firstVersionHostWithUninitialisedPaddingIsReadCorrectly() {
    NativeGame game("0 attack-id 77 0 0\n1 end - 0 0\n");
    game.owned = game.selected = {unit(11, "E1", 40, 50)};
    alignas(RU_Snapshot) int raw[sizeof(RU_Snapshot) / sizeof(int) + 8];
    for (int& word : raw) word = RU_FOCUS_BACKGROUND;
    FirstSnapshot& first = *new (raw) FirstSnapshot;
    first.size = sizeof first;
    first.frame = 100;
    first.singlePlayer = first.inputAllowed = 1;
    first.viewWidth = 1280;
    first.viewHeight = 720;
    first.money = 9925;
    first.owned = first.selected = game.owned.data();
    first.ownedCount = first.selectedCount = 1;
    first.aiming = first.draws = first.targetId = first.targetX = first.targetY = 0;
    first.texts = nullptr;
    first.textCount = 0;
    const RU_Snapshot* snapshot = reinterpret_cast<const RU_Snapshot*>(raw);
    game.snap.frame = 100;
    expect(RU_Step(game.context, snapshot, &game.signals, &game.host, &game.result) == 0,
           "a first-version snapshot of exactly its own size is accepted");
    const Lines expected{"100 qa play", "100 qa action=attack-id arg=77 due=0 elapsed=0",
                         "100 qa native=attack-id units=1 target=77 result=not-visible",
                         "100 qa finished result=not-visible"};
    if (game.lines != expected)
        for (const auto& l : game.lines) std::printf("  %s\n", l.c_str());
    expect(game.lines == expected,
           "no focus and no visible target is read from bytes a first-version host left uninitialised");
    char text[512];
    RU_State(snapshot, text, sizeof text);
    expect(std::strstr(text, "\"money\":9925,") && std::strstr(text, "\"visible\":[],\"build\":[]}"),
           "the state query reads the same snapshot the same way");
}
// A host built against the header as ticket 4 merged it, on x86, where a host
// really runs: `focus` directly after the first version.
void focusOnlyHostIsReadCorrectly() {
    NativeGame game("0 key F9 120 0\n1 end - 0 0\n");
    game.visible = {target(77, "HTNK", 45, 50)};
    game.snap.focus = RU_FOCUS_BACKGROUND;
    game.snap.size = RU_SIZE_THROUGH(RU_Snapshot, focus);
    game.run(2);
    expect(game.finished("complete") && game.lines[1] == "100 qa focus foreground=0",
           "a host that reports focus and nothing later has its focus read");
    game.sync();
    char text[512];
    RU_State(&game.snap, text, sizeof text);
    expect(std::strstr(text, "\"visible\":[]") != nullptr, "and no visible list");
}

// ---- `--replay` support: a fake host in which every native Action is accepted ----
// The player owns each named own object, sees every attack target, and
// has matching production or placement orders for the requested types.
void replayNativeSetup(NativeGame& game, const RU_Action* actions, int count) {
    for (int i = 0; i < count; ++i) {
        const RU_Action& a = actions[i];
        if (a.kind == RU_KIND_SELECT_ID || a.kind == RU_KIND_SELECT_ADD ||
            (a.kind == RU_KIND_CAMERA && std::strcmp(a.arg, "-")) || a.kind == RU_KIND_SELL ||
            a.kind == RU_KIND_REPAIR || a.kind == RU_KIND_TOGGLE_POWER || a.kind == RU_KIND_PRIMARY) {
            std::istringstream ids(a.arg);
            for (std::string id; std::getline(ids, id, ',');) {
                const int value = std::atoi(id.c_str());
                bool known = false;
                for (const auto& u : game.owned) known |= u.id == value;
                if (!known) game.owned.push_back(unit(value, "UNIT", 40 + int(game.owned.size()), 50));
            }
        } else if (a.kind == RU_KIND_ATTACK_ID) {
            game.visible.push_back(target(std::atoi(a.arg), "TARGET", 45, 50));
        } else if (a.kind == RU_KIND_PRODUCE || a.kind == RU_KIND_PLACE ||
                   a.kind == RU_KIND_SUSPEND || a.kind == RU_KIND_ABANDON) {
            const int state = a.kind == RU_KIND_PLACE ? RU_BUILD_READY :
                              a.kind == RU_KIND_PRODUCE ? RU_BUILD_AVAILABLE : RU_BUILD_PRODUCING;
            bool known = false;
            for (auto& b : game.build)
                if (!_stricmp(b.type, a.arg)) {
                    known = true;
                    if (state != RU_BUILD_AVAILABLE) b.state = state;
                }
            if (!known) game.build.push_back(offer(a.arg, state));
        }
    }
}
// The selection the fake host holds after an accepted select-id or select-add.
void replayNativeSelection(NativeGame& game, const RU_Action& a) {
    if (a.kind != RU_KIND_SELECT_ID && a.kind != RU_KIND_SELECT_ADD) return;
    if (a.kind == RU_KIND_SELECT_ID) game.selected.clear();
    std::istringstream ids(a.arg);
    for (std::string id; std::getline(ids, id, ',');)
        for (const auto& u : game.owned)
            if (u.id == std::atoi(id.c_str())) game.selected.push_back(u);
}

void nativeChecks() {
    firstVersionHostWithUninitialisedPaddingIsReadCorrectly();
    focusOnlyHostIsReadCorrectly();
    selectByIdReplacesTheSelection();
    selectByIdRefusals();
    selectAddKeepsTheSelection();
    moveToOrdersTheSelectionToACell();
    moveToRefusals();
    attackOrdersTheSelectionAtAVisibleTarget();
    attackRefusals();
    produceStartsWhatTheSidebarOffers();
    produceRefusals();
    placePutsAFinishedBuildingOnACell();
    placeRefusals();
    deployOrdersTheSelectionToDeploy();
    deployRefusals();
    stateQueryReturnsWhatThePlayerSees();
    stateReportsPowerAndTacticalViewWhenTheHostProvidesThem();
    stateMasksAnUnseenTargetAndUsesOnlyTheVisibleDisguise();
    dumpUsesOnlyKnownSelectionsAndPanelTargets();
    stateQueryShowsNothingTheHostDidNotList();
    stateFiltersOutSelectedIdsNeitherOwnedNorVisible();
    stateActionWritesTheStateToTheTrace();
    stateActionRefusals();
    nativeTraceKeepsOutOfTheCountedLines();
}
