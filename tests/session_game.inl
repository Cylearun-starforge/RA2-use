// Included by session_checks.cpp.
//
// `--game <run-dir> [options]` is a fake game for the Python checks: a loop that
// paints once per logic frame and does what a host does on each paint. It opens
// a Session when the run directory asks for one, else the Plan, so that an
// exported Plan replays in the same fake game. Trace lines go to events.log with
// the host's prefix. It never outlives `--seconds` (default 60).
//
//   --not-single-player      the snapshot says this is not a single-player game
//   --freeze-at <frame>      the logic frame stops advancing there (a paused game)
//   --block <from> <to>      input is not allowed on these frames
//   --panel-disabled-at <f>  from this frame the panel is disabled and input is not allowed
//   --seconds <n>            give up after this long
//   --rts                    include a factory and a tank in production
int fakeGame(int argc, char** argv) {
    const fs::path dir = fs::absolute(argv[2]);
    int freezeAt = -1, blockFrom = -1, blockTo = -1, panelAt = -1, seconds = 60;
    bool single = true, rts = false;
    for (int i = 3; i < argc; ++i) {
        const std::string option = argv[i];
        auto number = [&] { return i + 1 < argc ? std::atoi(argv[++i]) : -1; };
        if (option == "--not-single-player") single = false;
        else if (option == "--rts") rts = true;
        else if (option == "--freeze-at") freezeAt = number();
        else if (option == "--panel-disabled-at") panelAt = number();
        else if (option == "--seconds") seconds = number();
        else if (option == "--block") {
            blockFrom = number();
            blockTo = number();
        } else return 2;
    }
    SetEnvironmentVariableW(RU_BuildMarker(), dir.c_str());
    Game game;
    game.owned = {unit(7, "E1", 58, 70), unit(11, "AMCV", 60, 70), unit(12, "AMCV", 61, 70)};
    game.texts = {{20, 500, "synthetic"}};
    // One visible enemy, and a sidebar with one type on offer and one building ready.
    RU_Target enemy{77, 300, 300, {}, 65, 70, RU_SIDE_ENEMY};
    strncpy_s(enemy.type, "HTNK", _TRUNCATE);
    game.visible = {enemy};
    RU_Build infantry{{}, RU_BUILD_AVAILABLE}, power{{}, RU_BUILD_READY};
    strncpy_s(infantry.type, "E1", _TRUNCATE);
    strncpy_s(power.type, "GAPOWR", _TRUNCATE);
    game.build = {infantry, power};
    RU_Observation observation{};
    RU_Superweapon nuke{"NukeSpecial", 0, 5400, 1};
    std::vector<RU_UnitState> units;
    if (rts) {
        game.owned.push_back(unit(18, "GAWEAP", 62, 70));
        units.assign(game.owned.size(), RU_UnitState{"Guard", 0, RU_RANK_ROOKIE, -1, -1});
        units[0] = {"Attack", 77, RU_RANK_VETERAN, 2, -1};
        observation.size = sizeof observation;
        observation.power = {150, 90, 0};
        observation.viewport = {1112, 688, {40, 67}, {80, 73}, {60, 70}};
        observation.units = units.data();
        observation.superweapons = &nuke;
        observation.superweaponCount = 1;
        game.snap.observation = &observation;
        game.build.push_back(RU_Build{"MTNK", RU_BUILD_PRODUCING});
        game.host.building = [](void*, int, int id) -> int {
            return id == 18 ? RU_ORDER_ACCEPTED : RU_ORDER_REFUSED;
        };
        game.host.production = [](void* user, int kind, const char* type) -> int {
            auto* g = static_cast<Game*>(user);
            for (auto& item : g->build) {
                if (_stricmp(item.type, type)) continue;
                if (kind == RU_KIND_ABANDON) item.state = RU_BUILD_AVAILABLE;
                return RU_ORDER_ACCEPTED;
            }
            return RU_ORDER_REFUSED;
        };
    }
    game.snap.singlePlayer = single;

    std::ofstream log(dir / "events.log", std::ios::binary | std::ios::app);
    auto flush = [&] {
        for (const auto& line : game.lines) {
            const size_t space = line.find(' ');
            const int frame = std::atoi(line.c_str());
            log << "native frame=" << frame << " ms=" << 500000 + (frame - 100) * 66LL << ' '
                << line.c_str() + space + 1 << "\r\n";
        }
        log.flush();
        game.lines.clear();
    };

    const unsigned long pid = GetCurrentProcessId();
    RU_Session* session = RU_SessionOpen(&game.host, 4242, pid, RU_ABI);
    RU_Run* run = session ? nullptr : RU_RunOpen(&game.host, 4242, pid, RU_ABI);
    flush();
    if (!session && !run) return 3;

    const ULONGLONG deadline = GetTickCount64() + ULONGLONG(seconds) * 1000;
    int exitAfter = -1, code = 4; // 4: gave up
    while (GetTickCount64() < deadline) {
        const int frame = game.snap.frame;
        if (rts) {
            for (size_t i = 0; i < units.size(); ++i) {
                const auto it = game.groups.find(game.owned[i].id);
                units[i].group = it == game.groups.end() ? -1 : it->second;
            }
            nuke.ready = game.nukeReady;
            nuke.left = nuke.ready ? 0 : 5400;
        }
        const bool panelDisabled = panelAt >= 0 && frame >= panelAt;
        game.snap.inputAllowed = !(frame >= blockFrom && frame <= blockTo) && !panelDisabled;
        game.sync();
        RU_SessionState state{sizeof state, panelDisabled};
        if (session) RU_SessionStep(session, &game.snap, &state, &game.host, &game.result);
        else RU_RunStep(run, &game.snap, &game.host, &game.result);
        game.sync(); // the host's own step: the selection callback changed the list
        if (game.result.describe) {
            if (session) RU_SessionDescribe(session, &game.snap, &game.host);
            else RU_RunDescribe(run, &game.snap, &game.host);
        }
        flush();
        if (game.exits && exitAfter < 0) exitAfter = 3; // the engine handles the queued exit a few paints later
        if (exitAfter >= 0 && exitAfter-- == 0) {
            code = 0;
            break;
        }
        if (frame != freezeAt) ++game.snap.frame;
        Sleep(2);
    }
    RU_SessionClose(session);
    RU_RunClose(run);
    return code;
}
