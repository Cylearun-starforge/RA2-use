"""The Session, from the agent's side, against a fake game.

`session_checks.exe --game <run-dir>` is a loop that paints once per logic frame
and does what a host does on each paint, with a fake host. No real game, no real
run directory. Expected values are literals taken from the fake host's fields.

CMake builds the fake host. Override its path with RA2_USE_SESSION_GAME.
"""
import json
import subprocess
import sys
import time

import pytest

from ra2_use import evidence as ra2_use
from ra2_use import session as ra2_session
from tests import support


def wait_for(path, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if path.exists() and path.stat().st_size:
            return path.read_text(encoding="ascii")
        time.sleep(.01)
    raise AssertionError(f"{path.name} did not appear")


class SessionCase:
    @pytest.fixture(autouse=True)
    def setup_evidence(self, tmp_path, request):
        self.request = request
        self.game_bin = support.session_binary()
        self.root = tmp_path
        self.folder = self.root / "run"
        self.folder.mkdir()

    def start(self, *options, folder=None, session=True):
        """Start a fake game on a run directory and wait until it is ready."""
        folder = folder or self.folder
        if session:
            ra2_session.request_session(folder)
        (folder / "play.flag").touch()
        game = subprocess.Popen([self.game_bin, "--game", str(folder), "--seconds", "40", *options])
        self.request.addfinalizer(lambda: self.reap(game))
        wait_for(folder / "game.ready")
        return game

    @staticmethod
    def reap(game):
        if game.poll() is None:
            game.kill()
        game.wait(10)

    def connect(self, **options):
        session = ra2_session.Session(self.folder, **options)
        self.request.addfinalizer(session.close)
        return session

    def events(self, folder=None):
        text = ((folder or self.folder) / "events.log").read_bytes().decode("utf-8")
        return text.splitlines()

    def traced(self, part):
        return [line for line in self.events() if part in line]


class TestRequestAndReply(SessionCase):
    def test_action_reply_carries_the_frame_it_ran_on_and_its_trace(self):
        self.start()
        session = self.connect()
        reply = session.key("F9")
        assert (reply["status"], reply["reason"], reply["ran"]) == ("ok", "", True)
        assert (reply["verb"], reply["arg"], reply["x"], reply["y"]) == ("key", "F9", 120, 0)
        assert reply["frame"] >= 100
        assert reply["at"] == reply["frame"] - 100  # the fake game starts the Session on frame 100
        assert reply["trace"] == [f"qa action=key arg=F9 due={reply['at']} elapsed={reply['at']}"]
        line = f"native frame={reply['frame']} ms={500000 + reply['at'] * 66} {reply['trace'][0]}"
        assert self.traced("qa action=") == [line]

    def test_state_describes_own_units_money_and_selection(self):
        self.start()
        session = self.connect()
        reply = session.state()
        assert (reply["status"], reply["singlePlayer"], reply["panelDisabled"]) == ("ok", True, False)

        def own(ident, kind, x, selected=False):
            return dict(id=ident, type=kind, x=x, y=70, health=100, strength=100, selected=selected)
        # The one state query of the executor: own units, money, selection, visible targets, sidebar offers.
        assert reply["state"] == {
            "frame": reply["frame"], "money": 10000,
            "owned": [own(7, "E1", 58), own(11, "AMCV", 60), own(12, "AMCV", 61)],
            "selected": [],
            "visible": [dict(id=77, type="HTNK", x=65, y=70, health=300, strength=300, side="enemy")],
            "build": [dict(type="E1", state="available"), dict(type="GAPOWR", state="ready")],
        }
        assert reply["panel"] == dict(viewWidth=1280, viewHeight=720, aiming=0, draws=0, targetId=0,
                                              targetX=0, targetY=0, texts=[{"x": 20, "y": 500, "text": "synthetic"}])
        assert session.action("select", "AMCV")["status"] == "ok"
        state = session.state()["state"]
        assert state["selected"] == [11]
        assert [u["selected"] for u in state["owned"]] == [False, True, False]
        assert self.traced("qa session refused") == []  # a state query is not an Action and leaves no line
        assert self.traced("qa state=") == []

    def test_native_actions_reply_with_their_outcome(self):
        self.start()
        session = self.connect()
        reply = session.action("move-to", x=45, y=52)
        assert (reply["status"], reply["reason"]) == ("failed", "no-selection")
        assert session.action("select-id", "11,12")["trace"][1] == "qa native=select-id units=11,12 result=accepted"
        reply = session.action("move-to", x=45, y=52)
        assert (reply["status"], reply["trace"][1]) == ("ok", "qa native=move-to units=2 cell=45,52 result=accepted")
        # What the player does not own or cannot see is refused by the executor, with its reason.
        for verb, arg, reason in (("select-id", "77", "not-owned"), ("select-id", "999", "unknown-id"),
                                  ("attack-id", "999", "not-visible"), ("attack-id", "11", "own-target"),
                                  ("produce", "NOPE", "not-buildable"), ("place", "E1", "not-ready")):
            reply = session.action(verb, arg, 46 if verb == "place" else 0, 53 if verb == "place" else 0)
            assert (reply["status"], reply["reason"], reply["session"]) == ("failed", reason, "playing"), (verb, arg)
            assert reply["trace"][-1] == f"qa failed result={reason}"
        reply = session.action("state", "look")
        assert reply["trace"][1:] == [
            "qa state=look money=10000 owned=3 selected=2 visible=1 build=2",
            "qa own=E1 id=7 cell=58,70 hp=100 max=100 selected=0",
            "qa own=AMCV id=11 cell=60,70 hp=100 max=100 selected=1",
            "qa own=AMCV id=12 cell=61,70 hp=100 max=100 selected=1",
            "qa seen=HTNK id=77 cell=65,70 hp=300 max=300 side=enemy",
            "qa offer=E1 state=available",
            "qa offer=GAPOWR state=ready",
        ]

    def test_failed_action_returns_its_reason_and_is_not_retried(self):
        self.start()
        session = self.connect()
        reply = session.action("select", "NOPE")
        assert (reply["status"], reply["reason"], reply["ran"], reply["session"]) == ("failed", "not-selectable", True, "playing")
        assert reply["trace"][1] == "qa failed result=not-selectable"
        after = session.wait(reply["frame"] + 20)
        assert after["frame"] >= reply["frame"] + 20
        assert len(self.traced("qa action=select arg=NOPE ")) == 1
        assert session.action("move", x=300, y=400)["status"] == "ok"  # the Session goes on

    def test_unknown_verb_goes_through_the_executor_and_fails_there(self):
        self.start()
        reply = self.connect().action("teleport", "E1", 3, 4)
        assert (reply["status"], reply["reason"], reply["ran"]) == ("failed", "bad-action", True)

    def test_wait_answers_on_the_requested_logic_frame(self):
        self.start()
        session = self.connect()
        now = session.state()["frame"]
        reply = session.wait(now + 40)
        assert (reply["status"], reply["request"]) == ("ok", "wait")
        assert reply["frame"] >= now + 40
        assert reply["frame"] < now + 45

    def test_action_waits_until_input_is_allowed(self):
        self.start("--block", "100", "400")
        reply = self.connect().key("F9")
        assert (reply["status"], reply["frame"], reply["at"]) == ("ok", 401, 0)

    def test_screenshot_is_a_labelled_dump(self):
        self.start()
        session = self.connect()
        session.action("select", "AMCV")
        reply = session.screenshot("first_look")
        assert reply["status"] == "ok"
        assert reply["trace"][1:] == [
            "qa dump=first_look money=10000 selected=1 aiming=0 draws=0 cursor=200,200 target=0 cell=0,0",
            "qa unit=AMCV id=11 cell=60,70 hp=100 max=100",
            "qa textpos=20,500 text=synthetic",
        ]
        assert (self.folder / "screenshot.request").read_bytes() == b"first_look\r\n"
        assert reply["screenshot"] == str(self.folder / "step-first_look.png")

    def test_malformed_requests_are_refused_before_they_are_sent(self):
        self.start()
        session = self.connect()
        for verb, arg in (("dump", "a b"), ("dump", "x" * 25), ("dump", "a=b"), ("", "-"), ("v" * 16, "-")):
            with pytest.raises(ValueError):
                session.action(verb, arg)
        with pytest.raises(ValueError):
            session.key("F99")
        assert session.state()["status"] == "ok"
        assert self.traced("qa action=") == []


class TestRefusals(SessionCase):
    def test_no_action_outside_single_player(self):
        self.start("--not-single-player")
        session = self.connect()
        reply = session.key("F9")
        assert (reply["status"], reply["reason"], reply["ran"]) == ("refused", "not-single-player", False)
        wait_reply = session.wait(200)
        assert (wait_reply["status"], wait_reply["reason"]) == ("refused", "not-single-player")
        state = session.state()
        assert state["singlePlayer"] is False
        assert "state" not in state  # nothing about the game is described either
        assert "panel" not in state
        assert session.end()["reason"] == "not-single-player"
        assert self.traced("qa action=") == []
        assert len(self.traced("qa session refused request=action reason=not-single-player")) == 2
        assert len(self.traced("qa session refused request=wait reason=not-single-player")) == 1

    def test_disabled_panel_is_reported(self):
        game = self.start("--panel-disabled-at", "400")
        session = self.connect()
        assert session.state()["panelDisabled"] is False
        assert session.wait(400)["panelDisabled"] is True
        reply = session.key("F9")
        assert (reply["status"], reply["reason"], reply["ran"], reply["panelDisabled"]) == ("refused", "panel-disabled", False, True)
        assert self.traced("qa action=") == []
        assert self.traced("qa session withdrawn") == []
        session.close()
        ra2_session.leave_game(self.folder)
        assert game.wait(10) == 0
        assert ra2_session.summary(self.folder)["withdrawn"] == 0

    def test_one_agent_at_a_time(self):
        self.start()
        first = self.connect()
        with pytest.raises(ra2_session.SessionTimeout):
            ra2_session.Session(self.folder, timeout=.3)
        first.close()
        assert self.connect().state()["status"] == "ok"  # the next agent may connect


class TestTimeoutAndExit(SessionCase):
    def test_timeout_withdraws_the_action(self):
        self.start("--freeze-at", "105")  # the logic frame stands still, as in a paused game
        session = self.connect()
        session.wait(105)
        started = time.monotonic()
        with pytest.raises(ra2_session.SessionTimeout):
            session.key("F9", timeout=.4)
        assert time.monotonic() - started < 3
        with pytest.raises(ra2_session.SessionTimeout):
            session.wait(200, timeout=.4)
        assert session.state()["frame"] == 105  # the same object reconnects
        time.sleep(.3)
        assert self.traced("qa action=") == []  # no retry, and it does not run later
        assert len(self.traced("qa session withdrawn verb=key arg=F9")) == 1

    def test_killed_game_ends_a_pending_request_promptly(self):
        game = self.start("--freeze-at", "105")
        session = self.connect()
        session.wait(105)
        import threading
        threading.Timer(.3, game.kill).start()
        started = time.monotonic()
        with pytest.raises(ra2_session.GameExited):
            session.wait(100000, timeout=20)
        assert time.monotonic() - started < 5
        with pytest.raises(ra2_session.GameExited):
            session.state()
        with pytest.raises(ra2_session.GameExited):
            ra2_session.Session(self.folder, timeout=1)

    def test_leaving_the_game_answers_the_pending_request(self):
        game = self.start()
        session = self.connect()
        frame = session.key("F9")["frame"]
        import threading
        threading.Timer(.3, ra2_session.leave_game, [self.folder]).start()
        reply = session.wait(frame + 100000, timeout=20)
        assert (reply["status"], reply["reason"], reply["session"], reply["result"]) == ("refused", "game-exiting", "finished", "cancel")
        assert game.wait(10) == 0
        with pytest.raises(ra2_session.GameExited):
            session.state()
        assert wait_for(self.folder / "result.txt") == "cancel\n"
        summary = ra2_session.summary(self.folder)
        assert (summary["result"], summary["actions"], summary["refused"]) == ("cancel", 1, 1)


STEPS = [
    ("select", "AMCV", 0, 0),
    ("key", "F9", 120, 0),
    ("move", "-", 300, 400),
    ("click", "-", 123, 534),
    ("hover", "AMCV", 0, 0),
    ("map", "AMCV", 1, 0),
    ("dump", "after_map", 0, 0),
]


NATIVE_STEPS = [
    ("select-id", "11", 0, 0),
    ("select-add", "12", 0, 0),
    ("deploy", "-", 0, 0),
    ("move-to", "-", 45, 52),
    ("attack-id", "77", 0, 0),
    ("produce", "E1", 0, 0),
    ("place", "GAPOWR", 46, 53),
    ("state", "after_place", 0, 0),
]


class TestSummaryAndExport(SessionCase):
    def test_independent_hosts_keep_selection_exit_and_export_separate(self):
        """Exercise two real pipes with synthetic hosts, without launching a game."""
        other = self.root / "second"
        other.mkdir()
        first = self.start()
        second = self.start(folder=other)
        with ra2_session.Session(self.folder) as a, ra2_session.Session(other) as b:
            assert (a.pid, b.pid) == (first.pid, second.pid)
            assert a.action("select", "AMCV")["status"] == "ok"
            assert b.state()["state"]["selected"] == []
            assert b.action("select", "E1")["status"] == "ok"
            assert a.state()["state"]["selected"] == [11]
            assert a.end()["result"] == "complete"
            ra2_session.leave_game(self.folder)
            assert first.wait(10) == 0
            assert second.poll() is None
            assert b.state()["state"]["selected"] == [7]
            assert b.key("F9")["status"] == "ok"
            assert b.end()["result"] == "complete"
        ra2_session.leave_game(other)
        assert second.wait(10) == 0
        for folder, pid, actions in [
            (self.folder, first.pid, [["select", "AMCV"], ["end"]]),
            (other, second.pid, [["select", "E1"], ["key", "F9"], ["end"]]),
        ]:
            assert ra2_session.summary(folder)["pid"] == pid
            steps = ra2_session.export_plan(folder, self.root / f"plan-{pid}")
            assert [step[1:] for step in steps] == actions

    def play(self, steps=STEPS, end=True):
        game = self.start()
        session = self.connect()
        replies = []
        for verb, arg, x, y in steps:
            replies.append(session.action(verb, arg, x, y))
            session.wait(replies[-1]["frame"] + 7)
        if end:
            replies.append(session.end())
        session.close()
        ra2_session.leave_game(self.folder)
        assert game.wait(10) == 0
        return replies

    def test_end_writes_the_summary_into_the_evidence_directory(self):
        replies = self.play([("key", "F9", 120, 0), ("select", "NOPE", 0, 0)])
        assert (replies[-1]["status"], replies[-1]["session"], replies[-1]["result"]) == ("ok", "finished", "complete")
        assert (self.folder / "result.txt").read_bytes() == b"complete\r\n"
        summary = json.loads((self.folder / "session.json").read_text(encoding="utf-8"))
        assert summary == dict(protocol=1, pid=summary["pid"], result="complete", startFrame=100,
                                       endFrame=replies[-1]["frame"], requests=5, actions=3, failed=1, refused=0,
                                       withdrawn=0, connections=1, panelDisabled=0)
        assert ra2_session.summary(self.folder) == summary
        records = ra2_session.records(self.folder)
        assert [(r["index"], r["verb"], r["frame"], r["status"], r["reason"]) for r in records] == [(0, "key", replies[0]["frame"], "ok", ""),
                          (1, "select", replies[1]["frame"], "failed", "not-selectable"),
                          (2, "end", replies[2]["frame"], "ok", "")]
        # The markers Verification counts: one result, one exit, in that order.
        events = (self.folder / "events.log").read_bytes().decode("utf-8").replace("\r\n", "\n")
        end = replies[-1]["frame"]
        exit_frame = int(self.traced("qa exit queued=1")[0].split("frame=")[1].split()[0])
        debug = ("Adding event EXIT\nSawCompletion=1\n"
                 f"Processing EXIT event on frame {exit_frame}\nGame loop finished.\n")
        assert exit_frame >= end
        assert ra2_use.confirmed_exit(events, debug)
        assert len(self.traced("qa session end result=complete actions=3 failed=1 refused=0")) == 1

    def replay(self, out):
        """Replay an exported Plan in the same fake game; return both Traces up to the result."""
        game = self.start(folder=out, session=False)
        assert wait_for(out / "result.txt") == "complete\n"
        ra2_session.leave_game(out)
        assert game.wait(10) == 0

        def actions(lines):
            lines = [line for line in lines if " qa session " not in line and " qa ready " not in line]
            return lines[:next(i for i, line in enumerate(lines) if " qa finished " in line) + 1]
        return actions(self.events()), actions(self.events(out))

    def test_exported_native_actions_replay_to_the_same_trace(self):
        replies = self.play(NATIVE_STEPS)
        assert [r["status"] for r in replies] == ["ok"] * 9
        out = self.root / "replay"
        steps = ra2_session.export_plan(self.folder, out)
        frames = [r["frame"] - 100 for r in replies]
        # Every native kind, in the form a scenario writes it and Verification reads it back.
        assert steps == [
            [frames[0], "select-id", "11"], [frames[1], "select-add", "12"], [frames[2], "deploy"],
            [frames[3], "move-to", 45, 52], [frames[4], "attack-id", "77"], [frames[5], "produce", "E1"],
            [frames[6], "place", "GAPOWR", 46, 53], [frames[7], "state", "after_place"], [frames[8], "end"]]
        assert (out / "plan.txt").read_bytes().decode("ascii").splitlines() == [
            f"{frames[0]} select-id 11 0 0", f"{frames[1]} select-add 12 0 0", f"{frames[2]} deploy - 0 0",
            f"{frames[3]} move-to - 45 52", f"{frames[4]} attack-id 77 0 0", f"{frames[5]} produce E1 0 0",
            f"{frames[6]} place GAPOWR 46 53", f"{frames[7]} state after_place 0 0", f"{frames[8]} end - 0 0"]
        assert list(ra2_use.recorded_steps(out)) == steps
        session_trace, plan_trace = self.replay(out)
        # play, 9 Actions, 7 outcomes, the state (1 + 3 own + 1 seen + 2 offers), result
        assert len(session_trace) == 1 + 9 + 7 + 7 + 1
        assert plan_trace == session_trace
        assert [c["name"] for c in ra2_use.evaluate(out, {"steps": steps}) if not c["passed"]] == []
        assert "原生动作留痕" in [c["name"] for c in ra2_use.evaluate(out, {"steps": steps})]
        # The Session's own log passes the same check against the exported steps.
        assert [c["name"] for c in ra2_use.evaluate(self.folder, {"steps": steps}) if not c["passed"]] == []

    def test_export_refuses_a_native_action_with_a_parameter_it_does_not_take(self):
        # Each ran and failed in the executor; skip_failed must not be a way around the Plan format either.
        self.play([("move-to", "11", 45, 52), ("select-id", "11", 3, 0), ("key", "F9", 120, 0)])
        out = self.root / "replay"
        with pytest.raises(ValueError, match="failed"):
            ra2_session.export_plan(self.folder, out)
        assert [s[1] for s in ra2_session.export_plan(self.folder, out, skip_failed=True)] == ["key", "end"]
        for record in (dict(verb="move-to", arg="11", x=45, y=52), dict(verb="select-id", arg="11", x=3, y=0),
                       dict(verb="produce", arg="-", x=0, y=0), dict(verb="state", arg="look", x=0, y=1),
                       dict(verb="place", arg="-", x=46, y=53), dict(verb="deploy", arg="AMCV", x=0, y=0),
                       dict(verb="deploy", arg="-", x=1, y=0)):
            (self.folder / "session.jsonl").write_text(
                json.dumps({**record, "status": "ok", "at": 0, "index": 1}), encoding="utf-8"
            )
            with pytest.raises(ValueError):
                ra2_session.export_plan(self.folder, self.root / "invalid")

    def test_exported_plan_replays_to_the_same_trace(self):
        replies = self.play()
        out = self.root / "replay"
        steps = ra2_session.export_plan(self.folder, out)
        frames = [r["frame"] - 100 for r in replies]
        assert steps == [
            [frames[0], "select", "AMCV"], [frames[1], "key", "F9"], [frames[2], "move", 300, 400],
            [frames[3], "click", 123, 534], [frames[4], "hover", "AMCV", 0, 0], [frames[5], "map", "AMCV", 1, 0],
            [frames[6], "dump", "after_map"], [frames[7], "end"]]
        plan = (out / "plan.txt").read_bytes().decode("ascii")
        assert plan.splitlines()[1] == f"{frames[1]} key F9 120 0"
        assert plan.count("\n") == 8
        assert json.loads((out / "scenario.json").read_text(encoding="utf-8")) == {"steps": steps, "checks": []}
        assert list(ra2_use.recorded_steps(out)) == steps

        session_trace, plan_trace = self.replay(out)
        assert len(session_trace) == 1 + 8 + 2 + 3 + 1  # play, Actions, projections, dump lines, result
        assert plan_trace == session_trace
        # And the replayed run passes the offline checks against the exported steps.
        (out / "step-after_map.png").write_bytes(b"\x89PNG")
        assert [c["name"] for c in ra2_use.evaluate(out, {"steps": steps}) if not c["passed"]] == []

    def test_export_adds_the_end_a_session_did_not_reach(self):
        replies = self.play([("key", "F9", 120, 0)], end=False)
        steps = ra2_session.export_plan(self.folder, self.root / "replay")
        at = replies[0]["frame"] - 100
        assert steps == [[at, "key", "F9"], [at + 1, "end"]]
        assert ra2_session.summary(self.folder)["result"] == "cancel"

    def test_export_refuses_what_a_plan_cannot_hold(self):
        self.play([("key", "F9", 120, 0), ("select", "NOPE", 0, 0), ("move", "-", 300, 400)])
        out = self.root / "replay"
        with pytest.raises(ValueError, match="failed"):
            ra2_session.export_plan(self.folder, out)
        assert not out.exists()
        steps = ra2_session.export_plan(self.folder, out, skip_failed=True)
        assert [s[1] for s in steps] == ["key", "move", "end"]

    def test_export_refuses_a_key_the_plan_format_would_change(self):
        self.play([("key", "F9", 121, 0)])  # the Plan compiler would write 120 for F9
        with pytest.raises(ValueError, match="key"):
            ra2_session.export_plan(self.folder, self.root / "replay")

    def test_export_refuses_repeated_dump_labels(self):
        self.play([("dump", "look", 0, 0), ("dump", "LOOK", 0, 0)])
        with pytest.raises(ValueError, match="label"):
            ra2_session.export_plan(self.folder, self.root / "replay")


class TestCommandLine(SessionCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "ra2_use", "session", "--run", str(self.folder), *args],
                              capture_output=True, timeout=30, encoding="utf-8")

    def test_grid_shows_only_player_visible_terrain_and_ready_placements(self):
        self.start()
        probe = self.run_cli("grid", "99", "99", "1", "--type", "gapowr")
        assert probe.returncode == 0, probe.stderr
        reply = json.loads(probe.stdout)
        assert (reply["request"], reply["status"]) == ("grid", "ok")
        grid = reply["grid"]
        assert (grid["x"], grid["y"], grid["radius"], grid["type"]) == (99, 99, 1, "GAPOWR")
        assert len(grid["cells"]) == 9
        assert grid["cells"][4] == dict(x=99, y=99, shrouded=True)
        assert grid["cells"][5] == dict(x=100, y=99, shrouded=False, height=1, land="Water",
                                        passable=False, ore=0, placeable=False)
        assert grid["cells"][-1] == dict(x=100, y=100, shrouded=False, height=3, land="Clear",
                                         passable=True, ore=0, placeable=True)
        terrain = json.loads(self.run_cli("grid", "0", "0", "12").stdout)["grid"]
        assert len(terrain["cells"]) == 625
        assert terrain["cells"][0] == dict(x=-12, y=-12, shrouded=True)
        assert "type" not in terrain and all("placeable" not in c for c in terrain["cells"])
        # A full visible square with placement fields exceeds one pipe buffer.
        full = self.run_cli("grid", "300", "300", "12", "--type", "GAPOWR")
        assert full.returncode == 0, full.stderr
        assert len(json.loads(full.stdout)["grid"]["cells"]) == 625
        assert json.loads(self.run_cli("state").stdout)["actions"] == 0
        assert not (self.folder / "session.jsonl").exists()

    def test_grid_refuses_unready_types_and_bounds_without_running_an_action(self):
        self.start()
        for name in ("E1", "NOSUCH"):
            reply = self.run_cli("grid", "60", "70", "3", "--type", name)
            assert reply.returncode == 1
            refusal = json.loads(reply.stdout)
            assert refusal["reason"] == "not-ready" and "grid" not in refusal
        with self.connect() as session:
            for args in ((0, 0, 0), (0, 0, 13), (-1, 5, 1), (1, 512, 1), (1, 2, 1, "GAPOWR\n2 action end - 0 0")):
                with pytest.raises(ValueError):
                    session.grid(*args)
            assert session.state()["actions"] == 0

    def test_grid_requires_single_player(self):
        self.start("--not-single-player")
        result = self.run_cli("grid", "60", "70", "4")
        assert result.returncode == 1
        reply = json.loads(result.stdout)
        assert reply["reason"] == "not-single-player" and "grid" not in reply

    def test_state_tracks_group_and_superweapon_changes(self):
        self.start("--rts")
        before = json.loads(self.run_cli("state").stdout)["state"]
        assert before["power"] == dict(produced=150, consumed=90, low=False)
        assert before["viewport"] == dict(width=1112, height=688, topLeft=dict(x=40, y=67),
                                          bottomRight=dict(x=80, y=73), center=dict(x=60, y=70))
        assert before["owned"][0] == dict(id=7, type="E1", x=58, y=70, health=100, strength=100, selected=False,
                                          mission="Attack", targetId=77, veterancy="veteran", ammo=2, group=-1)
        assert before["superweapons"] == [dict(type="NukeSpecial", left=0, recharge=5400, ready=True)]
        assert self.run_cli("action", "select-id", "7").returncode == 0
        assert self.run_cli("action", "group-set", "-", "0", "0").returncode == 0
        assert self.run_cli("action", "fire-sw", "NukeSpecial", "60", "70").returncode == 0
        after = json.loads(self.run_cli("state").stdout)["state"]
        assert after["frame"] > before["frame"]
        assert [unit["group"] for unit in after["owned"]] == [0, -1, -1, -1]
        assert after["superweapons"] == [dict(type="NukeSpecial", left=5400, recharge=5400, ready=False)]
        assert len(ra2_session.records(self.folder)) == 3

    def test_virtual_keys_survive_session_export(self):
        game = self.start()
        keys = [("RIGHT", 2), ("CTRL+SHIFT+F9", 888), ("ALT+A", 1089), ("SHIFT+RIGHT", 258)]
        lines = []
        for name, code in keys:
            result = self.run_cli("key", name)
            assert result.returncode == 0, result.stderr
            reply = json.loads(result.stdout)
            assert (reply["arg"], reply["x"], reply["y"]) == (name, code, 0)
            lines.append(f"{reply['at']} key {name} {code} 0")
        assert self.run_cli("key", "SHIFT+CTRL+F9").returncode == 1
        assert self.run_cli("end").returncode == 0
        assert self.run_cli("leave").returncode == 0
        assert game.wait(10) == 0
        out = self.root / "replay"
        result = self.run_cli("export", str(out))
        assert result.returncode == 0, result.stderr
        assert (out / "plan.txt").read_text(encoding="ascii").splitlines()[:-1] == lines

    def test_one_request_per_invocation(self):
        game = self.start()
        done = self.run_cli("key", "F9")
        assert done.returncode == 0, done.stderr
        reply = json.loads(done.stdout)
        assert (reply["status"], reply["verb"], reply["x"]) == ("ok", "key", 120)
        failed = self.run_cli("action", "select", "NOPE")
        assert (failed.returncode, json.loads(failed.stdout)["reason"]) == (1, "not-selectable")
        assert json.loads(self.run_cli("state").stdout)["state"]["money"] == 10000
        assert self.run_cli("end").returncode == 0
        ra2_session.leave_game(self.folder)
        assert game.wait(10) == 0
        gone = self.run_cli("--timeout", "1", "state")
        assert gone.returncode == 4, gone.stdout
        assert json.loads(self.run_cli("summary").stdout)["actions"] == 3
        exported = self.run_cli("export", str(self.root / "replay"))
        assert exported.returncode == 1  # the failed select
        assert "failed" in exported.stderr
