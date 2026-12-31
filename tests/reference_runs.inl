// Included by executor_checks.cpp.
//
// Replay a saved Plan from a reference run through the
// executor and compare its Trace, byte for byte and frame for frame, with the
// lines the legacy QA driver left in events.log.
//
// Set RA2_USE_REFERENCE_RUNS to a directory that holds run directories (each with
// plan.txt and events.log). Skipped when unset. The files are only read.
//
// The fake host is fed from the reference itself: frames on which input was not
// allowed, callback answers, and the state a dump describes. So this proves the
// executor's timing rules, order and line formats, not the host's behaviour.
struct Reference {
    struct Line {
        int frame;
        std::string text;
    };
    std::vector<Line> lines;
};

bool startsWith(const std::string& text, const char* prefix) { return !text.rfind(prefix, 0); }

// The lines the Action executor writes during a Plan. `qa ready` belongs to the
// run directory and carries a process ID; `qa waiting` to the host.
bool executorLine(const std::string& text) {
    for (const char* prefix : {"qa play", "qa action=", "qa projection ", "qa dump=", "qa unit=", "qa textpos=",
                               "qa finished ", "qa exit "})
        if (startsWith(text, prefix)) return true;
    return false;
}

// 0 match, 1 mismatch, -1 not comparable (the Plan never started or was refused).
int compareRun(const fs::path& dir, std::string& why) {
    const std::string plan = slurp(dir / "plan.txt");
    static RU_Action actions[RU_MAX_ACTIONS];
    const int count = RU_ParsePlan(plan.c_str(), actions, RU_MAX_ACTIONS);
    if (count <= 0) {
        why = "the executor refuses this Plan (" + std::to_string(count) + ")";
        return 1;
    }
    Reference reference;
    {
        std::istringstream in(slurp(dir / "events.log"));
        std::string line;
        while (std::getline(in, line)) {
            if (!line.empty() && line.back() == '\r') line.pop_back();
            int frame = 0, used = 0;
            unsigned long long ms = 0;
            if (std::sscanf(line.c_str(), "native frame=%d ms=%llu %n", &frame, &ms, &used) != 2 || !used) continue;
            std::string text = line.substr(size_t(used));
            if (executorLine(text)) reference.lines.push_back({frame, text});
        }
    }
    const auto& ref = reference.lines;
    if (ref.empty() || ref[0].text != "qa play") {
        why = "no `qa play` line: the Plan did not start";
        return -1;
    }

    Game game(plan.c_str());
    game.snap.frame = ref[0].frame;
    Lines expected;
    for (const auto& l : ref) expected.push_back(std::to_string(l.frame) + " " + l.text);

    // Frames on which the reference ran each Action, and where it stopped.
    std::vector<int> ran;
    int stopFrame = -1, fallbackFrame = -1;
    for (const auto& l : ref) {
        if (startsWith(l.text, "qa action=")) ran.push_back(l.frame);
        if (startsWith(l.text, "qa exit queued=")) {
            stopFrame = l.frame;
            game.exitAnswer = l.text.back() == '1';
        }
        if (l.text == "qa exit fallback=window-close") fallbackFrame = l.frame;
    }
    const int lastFrame = ref.back().frame;
    size_t cursor = 0; // next reference line to feed the fake host from
    std::vector<std::string> texts;
    for (int frame = ref[0].frame; frame <= lastFrame; ++frame) {
        game.snap.frame = frame;
        while (cursor < ref.size() && ref[cursor].frame < frame) ++cursor;
        const int index = game.count("qa action="); // Actions run so far = position of the next one
        // Input is allowed unless the reference ran the due Action later than this frame.
        const bool due = index < count && frame - ref[0].frame >= actions[index].at;
        game.snap.inputAllowed = !due || (index < int(ran.size()) && ran[size_t(index)] == frame);
        // On the stop frame the reference may first have run an Action: paint once before the signal.
        game.signals.stop = stopFrame >= 0 && frame > stopFrame;
        game.signals.ms = fallbackFrame >= 0 && frame >= fallbackFrame && frame > stopFrame ? 5000 : 0;

        // Feed this frame's host answers and state from the reference.
        game.owned.clear();
        game.selected.clear();
        game.texts.clear();
        texts.clear();
        game.selectAnswer = 1;
        game.projectAnswer = 0;
        std::string failure;
        const RU_Action* action = due && game.snap.inputAllowed ? &actions[index] : nullptr;
        for (size_t i = cursor; i < ref.size() && ref[i].frame == frame; ++i) {
            const std::string& text = ref[i].text;
            int a, b, c, d, e, f;
            char type[64];
            if (std::sscanf(text.c_str(), "qa projection expected=%d,%d actual=%d,%d mouse=%d,%d", &a, &b, &c, &d, &e,
                            &f) == 6 && action) {
                game.owned.push_back(unit(1, action->arg, a - action->x, b - action->y));
                game.projection = RU_Projection{e, f, c, d};
                game.projectAnswer = 1;
            } else if (std::sscanf(text.c_str(),
                                   "qa dump=%*s money=%d selected=%*d aiming=%d draws=%d cursor=%*d,%*d target=%d cell=%d,%d",
                                   &a, &b, &c, &d, &e, &f) == 6) {
                game.snap.money = a;
                game.snap.aiming = b;
                game.snap.draws = c;
                game.snap.targetId = d;
                game.snap.targetX = e;
                game.snap.targetY = f;
            } else if (std::sscanf(text.c_str(), "qa unit=%63s id=%d cell=%d,%d hp=%d max=%d", type, &a, &b, &c, &d,
                                   &e) == 6) {
                game.selected.push_back(unit(a, type, b, c, d, e));
            } else if (std::sscanf(text.c_str(), "qa textpos=%d,%d text=", &a, &b) == 2) {
                texts.push_back(text.substr(text.find(" text=") + 6));
                game.texts.push_back({a, b, nullptr});
            } else if (startsWith(text, "qa finished result=")) {
                failure = text.substr(19);
            }
        }
        for (size_t i = 0; i < texts.size(); ++i) game.texts[i].utf8 = texts[i].c_str();
        // A dump with `selected=N` but fewer unit lines cannot be reproduced; it shows as a mismatch.
        if (action && action->kind == RU_KIND_SELECT) {
            if (failure == "selection-failed") game.selectAnswer = -1;
            if (failure == "not-selectable") game.selectAnswer = 0;
            game.owned.push_back(unit(1, action->arg, 0, 0));
        }
        game.paint();
        if (game.result.describe) {
            // Legacy dumps contain only the objects the player saw, without
            // separate ownership or visibility lists. Mark these IDs as known.
            game.owned = game.selected;
            if (game.snap.targetId) game.owned.push_back(unit(game.snap.targetId, "TARGET", 0, 0));
            game.sync();
            RU_Describe(game.context, &game.snap, &game.host);
        }
        if (frame == stopFrame) {
            game.signals.stop = 1;
            game.paint();
            if (fallbackFrame == frame) { // the game no longer advanced
                game.signals.ms = 5000;
                game.paint();
            }
        }
    }
    if (game.lines == expected) return 0;
    size_t i = 0;
    while (i < game.lines.size() && i < expected.size() && game.lines[i] == expected[i]) ++i;
    why = "line " + std::to_string(i + 1) + ": reference `" + (i < expected.size() ? expected[i] : "<none>") +
          "`, executor `" + (i < game.lines.size() ? game.lines[i] : "<none>") + "`";
    return 1;
}

int referenceRuns() {
    wchar_t root[1024];
    const DWORD n = GetEnvironmentVariableW(L"RA2_USE_REFERENCE_RUNS", root, 1024);
    if (!n || n >= 1024) {
        std::printf("reference runs: skipped (RA2_USE_REFERENCE_RUNS is not set)\n");
        return 0;
    }
    int same = 0, different = 0, skipped = 0;
    std::vector<fs::path> dirs;
    std::error_code error;
    for (const auto& entry : fs::directory_iterator(root, error))
        if (entry.is_directory(error)) dirs.push_back(entry.path());
    std::sort(dirs.begin(), dirs.end());
    for (const auto& dir : dirs) {
        if (!fs::is_regular_file(dir / "plan.txt", error) || !fs::is_regular_file(dir / "events.log", error)) {
            ++skipped;
            std::printf("reference run %s: skipped (no plan.txt or events.log)\n", dir.filename().string().c_str());
            continue;
        }
        std::string why;
        const int outcome = compareRun(dir, why);
        if (outcome == 0) ++same;
        else if (outcome > 0) ++different;
        else ++skipped;
        std::printf("reference run %s: %s%s%s\n", dir.filename().string().c_str(),
                    outcome == 0 ? "same Trace" : outcome > 0 ? "DIFFERENT" : "skipped", why.empty() ? "" : " - ",
                    why.c_str());
    }
    std::printf("reference runs: %d same, %d different, %d skipped\n", same, different, skipped);
    if (different) return 1;
    if (!same) {
        std::printf("FAILED: RA2_USE_REFERENCE_RUNS is set but no run could be compared\n");
        return 1;
    }
    return 0;
}
