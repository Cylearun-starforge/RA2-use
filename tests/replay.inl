// Included by executor_checks.cpp.
//
// `--replay plan.txt` prints the Trace of that Plan as an events.log, with the
// host's line prefix, from a fake host in which every Action succeeds. The
// Python tests feed it to the offline Verification code.
int replay(const char* planFile) {
    const std::string plan = slurp(planFile);
    RU_Action actions[RU_MAX_ACTIONS];
    const int count = RU_ParsePlan(plan.c_str(), actions, RU_MAX_ACTIONS);
    if (count <= 0) {
        std::fprintf(stderr, "Plan refused: %d\n", count);
        return 2;
    }
    NativeGame game(plan.c_str());
    replayNativeSetup(game, actions, count);
    // Every unit type the Plan names is owned once, in order of first use.
    for (int i = 0; i < count; ++i) {
        const int kind = actions[i].kind;
        if (kind != RU_KIND_SELECT && kind != RU_KIND_HOVER && kind != RU_KIND_MAP) continue;
        bool known = false;
        for (const auto& u : game.owned) known |= !_stricmp(u.type, actions[i].arg);
        if (!known) game.owned.push_back(unit(1000 + i, actions[i].arg, 60 + i, 70));
    }
    game.snap.frame = 250;
    game.snap.money = 10000;
    game.texts = {{20, 500, "synthetic"}};
    long long ms = 500000;
    auto flush = [&] {
        for (const auto& line : game.lines) {
            const size_t space = line.find(' ');
            std::printf("native frame=%s ms=%lld %s\r\n", line.substr(0, space).c_str(), ms, line.c_str() + space + 1);
        }
        game.lines.clear();
    };
    _setmode(_fileno(stdout), _O_BINARY);
    for (int guard = 0; guard < RU_MAX_FRAME + 64; ++guard, ++game.snap.frame, ms += 66) {
        // The cell the next projection will ask for is on screen and picked as itself.
        for (int i = 0; i < count; ++i) {
            if (actions[i].kind != RU_KIND_HOVER && actions[i].kind != RU_KIND_MAP) continue;
            if (actions[i].at != game.snap.frame - 250) continue;
            for (const auto& u : game.owned)
                if (!_stricmp(u.type, actions[i].arg)) {
                    game.projection = RU_Projection{640, 360, u.x + actions[i].x, u.y + actions[i].y};
                    break;
                }
        }
        game.paint();
        if (game.result.executed) replayNativeSelection(game, actions[game.result.index]);
        if (game.result.executed && actions[game.result.index].kind == RU_KIND_SELECT) {
            game.selected.clear();
            for (const auto& u : game.owned)
                if (!_stricmp(u.type, actions[game.result.index].arg)) {
                    game.selected.push_back(u);
                    break;
                }
        }
        if (game.result.describe) {
            game.sync();
            RU_Describe(game.context, &game.snap, &game.host);
        }
        flush();
        if (game.result.state == RU_STATE_FINISHED) break;
    }
    // The launcher stops the run a few frames after the result.
    game.snap.frame += 3;
    game.signals.stop = 1;
    game.paint();
    flush();
    return game.finished("complete") ? 0 : 1;
}
