// Included by executor_checks.cpp.
//
// Logical focus: a QA run accepts Actions without its window being the
// foreground window, and the Trace shows when it did.

void actionsRunWithoutTheForeground() {
    Game game("0 key F9 120 0\n2 end - 0 0\n");
    game.snap.focus = RU_FOCUS_BACKGROUND;
    game.run(4);
    const Lines expected{
        "100 qa play",
        "100 qa focus foreground=0",
        "100 qa action=key arg=F9 due=0 elapsed=0",
        "102 qa action=end arg=- due=2 elapsed=2",
        "102 qa finished result=complete",
    };
    expect(game.lines == expected, "a Plan runs without the foreground and the Trace says so");
}

// A host built before `focus` existed fills a shorter snapshot.
void hostThatDoesNotReportFocusBehavesAsBefore() {
    Game game("0 key F9 120 0\n1 end - 0 0\n");
    game.snap.focus = RU_FOCUS_BACKGROUND; // bytes past the size the host declares must not be read
    game.snap.size = int(offsetof(RU_Snapshot, focus));
    expect(game.paint() == 0, "a snapshot that ends before the focus field is accepted");
    ++game.snap.frame;
    expect(game.paint() == 0 && game.finished("complete"), "and the Plan runs");
    const Lines expected{"100 qa play", "100 qa action=key arg=F9 due=0 elapsed=0",
                         "101 qa action=end arg=- due=1 elapsed=1", "101 qa finished result=complete"};
    expect(game.lines == expected, "without a focus line in the Trace");
    game.snap.size = int(offsetof(RU_Snapshot, focus)) - 1;
    expect(game.paint() == -1, "a snapshot shorter than the first version is refused");
}

void focusChangesAreTracedOnce() {
    Game game("0 key F9 120 0\n6 end - 0 0\n");
    game.snap.focus = RU_FOCUS_FOREGROUND;
    game.run(2); // 100, 101
    game.snap.focus = RU_FOCUS_BACKGROUND;
    game.run(2); // 102, 103
    game.snap.focus = RU_FOCUS_FOREGROUND;
    game.run(3); // 104..106
    const Lines expected{
        "100 qa play",
        "100 qa action=key arg=F9 due=0 elapsed=0",
        "102 qa focus foreground=0",
        "104 qa focus foreground=1",
        "106 qa action=end arg=- due=6 elapsed=6",
        "106 qa finished result=complete",
    };
    expect(game.lines == expected, "losing and regaining the foreground leaves one Trace line each");
}

void otherGatesStillBlockInTheBackground() {
    Game game("0 key F9 120 0\n1 end - 0 0\n");
    game.snap.focus = RU_FOCUS_BACKGROUND;
    game.snap.inputAllowed = 0; // paused, input locked or chat editing
    game.run(3);
    expect(game.lines.empty() && game.result.state == RU_STATE_WAITING,
           "a paused or locked game still makes the Plan wait, and nothing is traced");
    game.snap.inputAllowed = 1;
    game.snap.singlePlayer = 0;
    game.run(2);
    expect(game.lines.empty(), "Logical focus does not lift the single-player restriction");
}
