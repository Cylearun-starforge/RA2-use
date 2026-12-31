// Included by executor_checks.cpp. Orders go through the same C interface as
// the Control DLL. Values here are literal Plan requests and expected Traces.
void cameraChecks() {
    NativeGame game("0 camera - 100 111\n1 end - 0 0\n");
    game.run(2);
    expect(game.finished("complete") && game.calls == Lines{"camera 0 100,111"} &&
               game.lines[2] == "100 qa native=camera cell=100,111 result=accepted",
           "camera can center on a distant cell without a selection");
    refused("camera refuses a hidden cell", "camera - 99 99", "qa native=camera cell=99,99 result=not-visible",
            "not-visible", 1, [](NativeGame& g) { g.orderAnswer = RU_ORDER_NOT_VISIBLE; });
    refused("camera is absent on a pre-RTS host", "camera - 100 111", nullptr, "unsupported", 0,
            [](NativeGame& g) { g.host.size = RU_SIZE_THROUGH(RU_Host, deploy); });
    refused("camera checks the cell", "camera - 100 512", nullptr, "bad-action", 0, none);

    NativeGame own("0 camera 11 0 0\n1 end - 0 0\n");
    own.owned = {unit(11, "E1", 40, 50)};
    own.run(2);
    expect(own.finished("complete") && own.calls == Lines{"camera 11 0,0"} &&
               own.lines[2] == "100 qa native=camera target=11 result=accepted",
           "camera can center on a live own object by ID");
    refused("camera rejects a foreign ID", "camera 77 0 0", "qa native=camera target=77 result=not-owned",
            "not-owned", 0, none);
    refused("a hidden ID and unknown ID are indistinguishable", "camera 145 0 0",
            "qa native=camera target=145 result=unknown-id", "unknown-id", 0, none);
    for (const char* request : {"camera 11 0 1", "camera 011 0 0", "camera 11,12 0 0", "camera 0x1234 0 0"})
        refused(request, request, nullptr, "bad-action", 0, none);
}

void postureChecks() {
    NativeGame game("0 stop - 0 0\n1 guard - 0 0\n2 scatter - 0 0\n3 end - 0 0\n");
    game.owned = game.selected = {unit(11, "E1", 40, 50), unit(12, "E1", 41, 50)};
    game.run(4);
    expect(game.finished("complete") && game.calls == Lines{"stop 0,0", "guard 0,0", "scatter 0,0"} &&
               game.lines[2] == "100 qa native=stop units=2 result=accepted" &&
               game.lines[4] == "101 qa native=guard units=2 result=accepted" &&
               game.lines[6] == "102 qa native=scatter units=2 result=accepted",
           "the same selection accepts stop, guard and scatter");
    refused("stop needs a selection", "stop - 0 0", "qa native=stop units=0 result=no-selection",
            "no-selection", 0, [](NativeGame& g) { g.selected.clear(); });
    refused("guard rejects a mixed selection", "guard - 0 0", "qa native=guard units=2 result=not-owned",
            "not-owned", 0, [](NativeGame& g) { g.selected.push_back(unit(77, "HTNK", 45, 50)); });
    refused("no selected unit can scatter", "scatter - 0 0", "qa native=scatter units=1 result=refused",
            "refused", 1, [](NativeGame& g) { g.orderAnswer = RU_ORDER_REFUSED; });
    for (const char* request : {"stop 11 0 0", "guard - 1 0", "scatter - 0 1"})
        refused(request, request, nullptr, "bad-action", 0, none);
}

void attackMoveChecks() {
    NativeGame game("0 attack-move - 45 52\n1 end - 0 0\n");
    game.owned = game.selected = {unit(11, "E1", 40, 50)};
    game.snap.singlePlayer = 0;
    game.run(2);
    expect(game.calls.empty() && game.lines.empty(), "combat orders never reach a non-single-player game");
    game.snap.singlePlayer = 1;
    game.run(2);
    expect(game.finished("complete") && game.calls == Lines{"attack-move 45,52"} &&
               game.lines[2] == "102 qa native=attack-move units=1 cell=45,52 result=accepted",
           "attack-move orders the own selection to a cell");
    refused("attack-move checks visibility", "attack-move - 99 99",
            "qa native=attack-move units=1 cell=99,99 result=not-visible", "not-visible", 1,
            [](NativeGame& g) { g.orderAnswer = RU_ORDER_NOT_VISIBLE; });
    refused("attack-move needs a selection", "attack-move - 14 15",
            "qa native=attack-move units=0 cell=14,15 result=no-selection", "no-selection", 0,
            [](NativeGame& g) { g.selected.clear(); });
    for (const char* request : {"attack-move 11 5 5", "attack-move - -1 0", "attack-move - 1 512"})
        refused(request, request, nullptr, "bad-action", 0, none);
}

void groupChecks() {
    NativeGame game("0 group-set - 0 0\n1 group-select - 9 0\n2 end - 0 0\n");
    game.owned = game.selected = {unit(11, "E1", 40, 50)};
    game.run(1);
    game.selected.clear();
    game.run(2);
    expect(game.finished("complete") && game.calls == Lines{"set 0", "select group 9"} &&
               game.lines[2] == "100 qa native=group-set group=0 result=accepted" &&
               game.lines[4] == "101 qa native=group-select group=9 result=accepted",
           "group numbers span zero through nine and recalling a group needs no current selection");
    refused("group-set needs a selection", "group-set - 1 0", "qa native=group-set group=1 result=no-selection",
            "no-selection", 0, [](NativeGame& g) { g.selected.clear(); });
    refused("empty group cannot be recalled", "group-select - 1 0", "qa native=group-select group=1 result=refused",
            "refused", 1, [](NativeGame& g) { g.orderAnswer = RU_ORDER_REFUSED; });
    for (const char* request : {"group-set - 10 0", "group-select - -1 0", "group-set - 2 1", "group-select 1 0 0"})
        refused(request, request, nullptr, "bad-action", 0, none);
}

void buildingChecks() {
    NativeGame game("0 primary 18 0 0\n1 repair 18 0 0\n2 toggle-power 18 0 0\n3 sell 18 0 0\n4 end - 0 0\n");
    game.owned = {unit(18, "GAWEAP", 40, 50)};
    game.run(5);
    expect(game.finished("complete") && game.calls == Lines{"primary 18", "repair 18", "power 18", "sell 18"} &&
               game.lines[2] == "100 qa native=primary target=18 result=accepted" &&
               game.lines[4] == "101 qa native=repair target=18 result=accepted" &&
               game.lines[6] == "102 qa native=toggle-power target=18 result=accepted" &&
               game.lines[8] == "103 qa native=sell target=18 result=accepted",
           "building orders name their own target independently of the current selection");
    refused("cannot sell another player's building", "sell 77 0 0", "qa native=sell target=77 result=not-owned",
            "not-owned", 0, none);
    refused("cannot repair an unknown ID", "repair 145 0 0", "qa native=repair target=145 result=unknown-id",
            "unknown-id", 0, none);
    const auto notAllowed = [](NativeGame& g) { g.orderAnswer = RU_ORDER_REFUSED; };
    refused("a building cannot be powered down", "toggle-power 11 0 0", "qa native=toggle-power target=11 result=refused",
            "refused", 1, notAllowed);
    refused("a non-factory cannot be primary", "primary 11 0 0", "qa native=primary target=11 result=refused",
            "refused", 1, notAllowed);
    refused("the engine forbids the sale", "sell 11 0 0", "qa native=sell target=11 result=refused",
            "refused", 1, notAllowed);
    for (const char* request : {"sell 11,12 0 0", "repair - 0 0", "toggle-power 11 0 1", "primary 11 1 0"})
        refused(request, request, nullptr, "bad-action", 0, none);
}

void productionChecks() {
    NativeGame game("0 suspend mtnk 0 0\n1 abandon MTNK 0 0\n2 abandon GAPOWR 0 0\n3 end - 0 0\n");
    game.build = {offer("MTNK", RU_BUILD_PRODUCING), offer("GAPOWR", RU_BUILD_READY)};
    game.run(4);
    expect(game.finished("complete") && game.calls == Lines{"suspend MTNK", "abandon MTNK", "abandon GAPOWR"} &&
               game.lines[2] == "100 qa native=suspend type=MTNK result=accepted" &&
               game.lines[4] == "101 qa native=abandon type=MTNK result=accepted" &&
               game.lines[6] == "102 qa native=abandon type=GAPOWR result=accepted",
           "queue orders name the sidebar type and a completed building can be cancelled");
    refused("a finished order cannot be paused", "suspend GAPOWR 0 0",
            "qa native=suspend type=GAPOWR result=not-producing", "not-producing", 0,
            [](NativeGame& g) { g.build = {offer("GAPOWR", RU_BUILD_READY)}; });
    refused("a type offered but never ordered cannot be cancelled", "abandon E1 0 0",
            "qa native=abandon type=E1 result=not-producing", "not-producing", 0,
            [](NativeGame& g) { g.build = {offer("E1")}; });
    refused("no sidebar order for this type", "abandon NONEXISTENT 0 0",
            "qa native=abandon type=NONEXISTENT result=not-buildable", "not-buildable", 0, none);
    refused("a queued item cannot pause a different active product", "suspend MTNK 0 0",
            "qa native=suspend type=MTNK result=refused", "refused", 1,
            [](NativeGame& g) {
                g.build = {offer("MTNK", RU_BUILD_PRODUCING)};
                g.orderAnswer = RU_ORDER_REFUSED;
            });
    for (const char* request : {"suspend - 0 0", "abandon ! 0 0", "suspend MTNK 1 0", "abandon MTNK 0 1"})
        refused(request, request, nullptr, "bad-action", 0, none);
}

void rtsChecks() {
    cameraChecks();
    postureChecks();
    attackMoveChecks();
    groupChecks();
    buildingChecks();
    productionChecks();
    NativeGame game("0 fire-sw NukeSpecial 60 70\n1 end - 0 0\n");
    game.run(2);
    expect(game.finished("complete") && game.calls == Lines{"fire NukeSpecial 60,70"} &&
               game.lines[2] == "100 qa native=fire-sw type=NukeSpecial cell=60,70 result=accepted",
           "the player can launch a ready superweapon at a visible cell");
    RU_Superweapon charging{"NukeSpecial", 1, 5400, 0};
    RU_Observation radar{};
    radar.size = sizeof radar;
    radar.superweapons = &charging;
    radar.superweaponCount = 1;
    auto observe = [&radar](NativeGame& g) { g.snap.observation = &radar; };
    refused("a charging weapon is rejected before issuing the order", "fire-sw nukespecial 60 70",
            "qa native=fire-sw type=nukespecial cell=60,70 result=not-ready", "not-ready", 0, observe);
    refused("a missing weapon is rejected before issuing the order", "fire-sw Missing 60 70",
            "qa native=fire-sw type=Missing cell=60,70 result=not-owned", "not-owned", 0, observe);
    refused("a hidden target refuses the launch", "fire-sw NukeSpecial 99 99",
            "qa native=fire-sw type=NukeSpecial cell=99,99 result=not-visible", "not-visible", 1,
            [](NativeGame& g) { g.orderAnswer = RU_ORDER_NOT_VISIBLE; });
    refused("a missing weapon cannot fire", "fire-sw Missing 60 70",
            "qa native=fire-sw type=Missing cell=60,70 result=not-owned", "not-owned", 1,
            [](NativeGame& g) { g.orderAnswer = RU_ORDER_NOT_OWNED; });
    refused("a charging weapon does not fire or retry", "fire-sw Charging 60 70",
            "qa native=fire-sw type=Charging cell=60,70 result=not-ready", "not-ready", 1,
            [](NativeGame& g) { g.orderAnswer = RU_ORDER_NOT_READY; });
    for (const char* request : {"fire-sw - 5 5", "fire-sw bad! 5 5", "fire-sw EMP 0 -1", "fire-sw EMP 512 1"})
        refused(request, request, nullptr, "bad-action", 0, none);
}
